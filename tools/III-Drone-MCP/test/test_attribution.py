"""Each state-changing MCP tool call is named to the system daemon (docs/flight-data.md "Requests")."""

from types import SimpleNamespace

import pytest

from iii_drone_mcp import attribution


class _Daemon:
    def __init__(self, socket_path="/"):
        self.socket_path = socket_path
        self.recorded = []

    def record_request(self, action, **fields):
        self.recorded.append((action, fields))
        return {"recorded": True}


MCP = {"kind": "mcp", "user": "iii", "host": "int1", "pid": 50, "command_line": "python3 -m iii_drone_mcp.mcp_server"}


@pytest.mark.parametrize(("tool", "arguments", "expected"), [
    ("px4", {"command": "land"}, True),
    ("px4", {"command": "status"}, False),
    ("system", {"command": "shutdown"}, True),
    ("system", {"command": "status"}, False),
    ("configuration", {"command": "set"}, True),
    ("configuration", {"command": "get"}, False),
    ("operation.fly_to_position", {}, True),
    ("mission.activate_mode", {}, True),
    ("operation.goal_status", {}, False),
    ("sim.observe_window", {}, False),
    ("flight_data", {"command": "list"}, False),
])
def test_which_tool_calls_are_recorded(tool, arguments, expected):
    assert attribution.mutating(tool, arguments) is expected


def test_a_tool_call_is_recorded_started_and_succeeded_with_its_call_id():
    daemon = _Daemon()
    tracker = attribution.ToolAttribution(daemon, requester=MCP)
    seen = []

    def handler(arguments):
        seen.append(attribution.current_call())
        return SimpleNamespace(success=True, message="landed")

    result = tracker.wrap("px4", handler)({"command": "land", "api_token": "x", "note": "y" * 500})

    assert result.success
    (started_action, started), (ended_action, ended) = daemon.recorded
    call_id = started["operation_id"]
    assert seen == [("px4", call_id)] and call_id.startswith("mcp-")
    assert started_action == ended_action == "px4"
    assert started["outcome"] == "started" and ended["outcome"] == "succeeded"
    assert started["requester"]["tool"] == "px4" and started["requester"]["call_id"] == call_id
    assert started["requester"]["pid"] == 50
    assert started["arguments"]["command"] == "land" and "api_token" not in started["arguments"]
    assert len(started["arguments"]["note"]) == attribution.MAX_ARGUMENT_CHARS
    assert attribution.current_call() is None


def test_a_failing_or_raising_tool_is_recorded_failed_and_read_only_tools_are_not_recorded():
    daemon = _Daemon()
    tracker = attribution.ToolAttribution(daemon, requester=MCP)
    tracker.wrap("px4", lambda arguments: SimpleNamespace(success=False, message="denied"))({"command": "arm"})
    with pytest.raises(RuntimeError):
        tracker.wrap("operation.cancel", lambda arguments: (_ for _ in ()).throw(RuntimeError("boom")))({})
    tracker.wrap("px4", lambda arguments: SimpleNamespace(success=True))({"command": "status"})
    outcomes = [(action, fields["outcome"], fields.get("error")) for action, fields in daemon.recorded]
    assert outcomes == [("px4", "started", None), ("px4", "failed", "denied"),
                        ("operation.cancel", "started", None), ("operation.cancel", "failed", "RuntimeError: boom")]


def test_no_daemon_and_a_failing_daemon_never_fail_the_tool():
    class Broken(_Daemon):
        def record_request(self, action, **fields):
            raise OSError("connection refused")

    for daemon in (_Daemon(socket_path="/nonexistent/daemon.sock"), Broken()):
        tracker = attribution.ToolAttribution(daemon, requester=MCP)
        assert tracker.wrap("px4", lambda arguments: "ok")({"command": "land"}) == "ok"
    assert daemon.recorded == []


def test_the_cli_commands_of_a_tool_call_name_it():
    pytest.importorskip("iii_drone_runtime")
    tracker = attribution.ToolAttribution(_Daemon(), requester=MCP)
    assert tracker.child_environment({"PATH": "/bin"}) == {"PATH": "/bin"}  # no call running

    def handler(arguments):
        return tracker.child_environment({"PATH": "/bin"}), tracker.header()

    env, header = tracker.wrap("system", handler)({"command": "shutdown"})
    assert env["III_REQUESTER_KIND"] == "mcp" and env["III_REQUESTER_TOOL"] == "system"
    assert env["III_REQUESTER_CALL"].startswith("mcp-") and '"pid":50' in env["III_REQUESTER_ORIGIN"]
    assert '"tool":"system"' in header["X-III-Requester"]


def test_the_flight_timeline_shows_who_asked():
    from iii_drone_mcp import flight_layout

    refused = {"event": "system_request", "command": "shutdown", "outcome": "refused",
               "requester": {"kind": "gui"}, "error": "armed"}
    assert flight_layout.event_note(refused) == ("request", "shutdown refused by gui: armed")
