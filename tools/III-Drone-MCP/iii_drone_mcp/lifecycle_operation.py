"""The system daemon's lifecycle operation, step by step, in the MCP's system tool results.

``system`` (boot, start, stop, restart, shutdown, service_restart) runs the
III CLI, whose stderr carries the operation's steps as they happened (the
renderer every text client shares, ``iii_drone_contracts.lifecycle_text``).
This adds the same operation as data (``lifecycle_operation``): its state,
error and warnings, and the steps that failed or are still coming up, read
from the Runtime API's ``GET /cli/system/lifecycle``. A step still starting is
never a failure; only ``failed`` steps are.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Mapping
from urllib.request import Request, urlopen

from iii_drone_mcp.vehicle_safety import runtime_api_url

LIFECYCLE_COMMANDS = ("boot", "start", "stop", "restart", "shutdown", "service_restart")


def _fetch_json(url: str, timeout_sec: float) -> dict[str, Any]:
    request = Request(url, headers={"Accept": "application/json"})
    with urlopen(request, timeout=timeout_sec) as response:  # noqa: S310 - the local Runtime API
        return json.loads(response.read().decode("utf-8") or "{}")


def summary(operation: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The operation, compact: what an agent needs to judge the result."""
    if not isinstance(operation, Mapping):
        return None
    steps = [step for step in operation.get("steps") or [] if isinstance(step, Mapping)]

    def pick(state: str) -> list[dict[str, Any]]:
        return [
            {key: step.get(key) for key in ("phase", "label", "detail", "elapsed_s")}
            for step in steps
            if step.get("state") == state
        ]

    return {
        "id": operation.get("id"),
        "title": operation.get("title"),
        "state": operation.get("state"),
        "elapsed_s": operation.get("elapsed_s"),
        "error": operation.get("error"),
        "result": operation.get("result"),
        "warnings": list(operation.get("warnings") or []),
        "step_count": len(steps),
        "failed_steps": pick("failed"),
        # Still coming up when it ended (not failed): iii system start waits for them.
        "waiting_steps": pick("waiting"),
    }


def latest(
    *,
    url: str | None = None,
    timeout_sec: float = 3.0,
    fetch: Callable[[str, float], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """``{"lifecycle_operation": summary}`` of the latest operation, or ``{"lifecycle_operation_error": ...}``."""
    base = (url or runtime_api_url()).rstrip("/")
    try:
        reply = (fetch or _fetch_json)(f"{base}/cli/system/lifecycle", timeout_sec)
    except Exception as exc:  # noqa: BLE001 - only extra data; the CLI's output stays the result
        return {"lifecycle_operation_error": str(exc) or type(exc).__name__}
    operation = reply.get("operation") if isinstance(reply, dict) else None
    return {"lifecycle_operation": summary(operation)}
