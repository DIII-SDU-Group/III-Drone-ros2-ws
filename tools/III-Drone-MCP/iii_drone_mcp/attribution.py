"""Which MCP tool call asked for what (docs/flight-data.md "Requests").

Many MCP tools change the system or the vehicle without the system daemon
or the Runtime API in between: a PX4 command over MAVSDK or ``/fmu/in``, a
custom operation goal, a mission mode, a ROS service. Each such tool call is
named to the system daemon (``record_request``), which logs it and writes
``system_request`` (``started``) and ``system_request_result`` (``succeeded``
or ``failed``) into the open flight, with the tool, its arguments, the call
id and this process (user, host, pid, command line). The III CLI commands a
tool runs name the same tool and call id (``child_environment``), and the
Runtime API requests carry it in the ``X-III-Requester`` header, so the
daemon's and the Runtime API's lines join on the call id.

Read-only tools (status, observation, logs, flight data) are not recorded.
Recording never fails or delays a tool by more than ``RECORD_TIMEOUT_S``: a
daemon that does not run (a SIM stack being booted) is skipped.
"""

from __future__ import annotations

import os
import threading
import uuid
from typing import Any, Callable, Mapping

# Tools that change nothing (observation, status, the MCP's own goal registry).
READ_ONLY_TOOLS = frozenset({
    "operation.resolve_fixture_target", "operation.goal_status", "operation.goal_feedback",
    "operation.goal_result", "operation.wait_goal", "operation.active", "operation.list_goals",
    "operation.goal_registry_status", "operation.clear_completed_goals", "operation.prune_goals",
    "operation.discover_active_goals", "operation.status", "mission.status", "mission.get_catalog",
    "perception.get_powerline_overview", "perception.get_pylon_overview", "perception.wait_powerline_lines",
    "workflow.mission_deploy_status", "runtime.discover_container", "px4.health", "px4.safety",
    "px4.ulog_events", "logs", "safety.critical_nodes", "inspect", "topic", "flight_data", "gazebo",
})
READ_ONLY_PREFIXES = ("sim.",)
# Tools with a ``command``: the commands that change nothing.
READ_ONLY_COMMANDS = {
    "system": frozenset({"status", "service_list"}),
    "simulation": frozenset({"status"}),
    "configuration": frozenset({"get", "get_yaml", "get_declared", "files", "current_file"}),
    "px4": frozenset({"status", "health", "get_param"}),
}
RECORD_TIMEOUT_S = 1.0
MAX_ARGUMENT_CHARS = 120

_local = threading.local()


def mutating(tool: str, arguments: Mapping[str, Any] | None) -> bool:
    """Whether a tool call can change the system or the vehicle."""
    if tool in READ_ONLY_TOOLS or tool.startswith(READ_ONLY_PREFIXES):
        return False
    commands = READ_ONLY_COMMANDS.get(tool)
    if commands is not None:
        return str((arguments or {}).get("command") or "") not in commands
    return True


def _requester_module():
    try:
        from iii_drone_runtime.daemon import requester as loader
    except ImportError:  # silent: no Runtime package; tool calls go unrecorded
        return None
    return loader.load()


def _short(value: Any) -> Any:
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    text = str(value)
    return text if len(text) <= MAX_ARGUMENT_CHARS else text[: MAX_ARGUMENT_CHARS - 3] + "..."


def recorded_arguments(arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    """The tool's arguments as recorded: scalars, long values cut, nothing secret-looking."""
    found: dict[str, Any] = {}
    for key, value in dict(arguments or {}).items():
        upper = str(key).upper()
        if any(marker in upper for marker in ("TOKEN", "SECRET", "PASSWORD", "PASSPHRASE", "KEY")):
            continue
        found[str(key)] = _short(value)
    return found


def current_call() -> tuple[str, str] | None:
    """(tool, call id) of the tool call running on this thread."""
    return getattr(_local, "call", None)


class ToolAttribution:
    """Names each state-changing tool call to the system daemon."""

    def __init__(self, daemon_client: Any = None, requester: Mapping[str, Any] | None = None):
        self._client = daemon_client
        self._requester = dict(requester) if requester else None
        self._resolved = requester is not None

    @property
    def requester(self) -> dict | None:
        """This MCP process as a requester (kind ``mcp``)."""
        if not self._resolved:
            module = _requester_module()
            try:
                self._requester = module.for_process("mcp") if module is not None else None
            except Exception:  # noqa: BLE001  # silent: attribution never fails a tool
                self._requester = None
            self._resolved = True
        return self._requester

    def _daemon(self) -> Any:
        if self._client is None:
            from iii_drone_runtime.daemon.client import DaemonClient

            self._client = DaemonClient()
        return self._client

    def _record(self, tool: str, call_id: str, outcome: str, *, arguments: Mapping[str, Any] | None = None,
                error: str | None = None) -> None:
        requester = dict(self.requester or {"kind": "mcp", "pid": os.getpid()})
        requester.update({"tool": tool, "call_id": call_id})
        try:
            client = self._daemon()
            socket_path = getattr(client, "socket_path", None)
            if socket_path is not None and not os.path.exists(str(socket_path)):
                return  # silent: no daemon runs; nothing to record into
            client.record_request(tool, outcome=outcome, arguments=recorded_arguments(arguments),
                                  requester=requester, operation_id=call_id, error=error,
                                  timeout_sec=RECORD_TIMEOUT_S)
        except Exception:  # noqa: BLE001  # silent: an older or busy daemon; the tool goes on
            return

    def wrap(self, tool: str, handler: Callable[[Mapping[str, Any]], Any]) -> Callable[[Mapping[str, Any]], Any]:
        """``handler`` with its state-changing calls named to the daemon."""

        def call(arguments: Mapping[str, Any]) -> Any:
            if not mutating(tool, arguments) or current_call() is not None:
                return handler(arguments)
            call_id = f"mcp-{uuid.uuid4().hex[:12]}"
            self._record(tool, call_id, "started", arguments=arguments)
            _local.call = (tool, call_id)
            outcome, error = "failed", None
            try:
                result = handler(arguments)
                success = bool(getattr(result, "success", True))
                outcome = "succeeded" if success else "failed"
                if not success:
                    error = _short(getattr(result, "message", None) or "the tool reported a failure")
                return result
            except BaseException as exc:
                error = _short(f"{type(exc).__name__}: {exc}")
                raise
            finally:
                _local.call = None
                self._record(tool, call_id, outcome, error=error)

        return call

    def child_environment(self, env: dict[str, str]) -> dict[str, str]:
        """``env`` for a CLI command a tool runs: it names this tool call as its requester."""
        running = current_call()
        module = _requester_module()
        requester = self.requester
        if running is None or module is None or not requester:
            return env
        tool, call_id = running
        return module.child_environment(requester, env, kind="mcp", tool=tool, call_id=call_id)

    def header(self) -> dict[str, str]:
        """``X-III-Requester`` for a Runtime API request a tool makes."""
        module = _requester_module()
        requester = dict(self.requester or {})
        if module is None or not requester:
            return {}
        running = current_call()
        if running is not None:
            requester.update({"tool": running[0], "call_id": running[1]})
        return {module.HEADER: module.encode(requester)}


# One per process: the MCP server, ``iii_drone_mcp_call`` and the batch runner.
DEFAULT = ToolAttribution()
