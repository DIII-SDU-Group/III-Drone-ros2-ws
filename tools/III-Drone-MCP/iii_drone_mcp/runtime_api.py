"""Runtime API commands for MCP tools that change the aircraft's state.

Mutating mission tools go through the Runtime API's command dispatcher
(``POST /cli/commands``, sessionless, as ``iii`` on the Pi uses it), never
straight to an onboard ROS service: the Runtime API applies its gates (for
mission selection the maintenance-safe gate: disarmed, landed, a safe PX4
navigation state, no mission or custom operation running) and records the
decision in its event log, and the mission executor below it holds arming
and refuses an armed or flying aircraft (docs/arming-hold-audit-2026-12-09.md, D3).
"""

from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from .flight_layout import runtime_api_url

COMMANDS_PATH = "/cli/commands"


def command(
    command_id: str,
    parameters: dict[str, Any] | None = None,
    *,
    url: str | None = None,
    timeout_sec: float = 30.0,
    client_label: str = "mcp",
) -> dict[str, Any]:
    """Send one dispatcher command; the Runtime API's response (accepted or not).

    Raises ``RuntimeError`` when the Runtime API cannot answer.
    """

    base = (url or runtime_api_url()).rstrip("/")
    body = json.dumps(
        {
            "request_id": f"mcp-{uuid4()}",
            "command_id": command_id,
            "client_label": client_label,
            "parameters": parameters or {},
        }
    ).encode("utf-8")
    request = Request(
        f"{base}{COMMANDS_PATH}",
        data=body,
        method="POST",
        # Who asks: the MCP tool call (docs/flight-data.md "Requests").
        headers={"Content-Type": "application/json", "Accept": "application/json", **_requester_header()},
    )
    try:
        with urlopen(request, timeout=timeout_sec) as response:
            raw = response.read().decode("utf-8")
    except HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace").strip()
        except Exception:  # noqa: BLE001 - the status code is enough
            pass
        raise RuntimeError(f"{base}{COMMANDS_PATH}: HTTP {exc.code}{': ' + detail if detail else ''}") from exc
    except (URLError, OSError) as exc:
        raise RuntimeError(f"Runtime API unavailable at {base}: {getattr(exc, 'reason', exc)}") from exc
    try:
        answer = json.loads(raw) if raw else {}
    except ValueError as exc:
        raise RuntimeError(f"{base}{COMMANDS_PATH} returned invalid JSON") from exc
    if not isinstance(answer, dict):
        raise RuntimeError(f"{base}{COMMANDS_PATH} returned {type(answer).__name__}, not an object")
    return answer


def _requester_header() -> dict[str, str]:
    from .attribution import DEFAULT

    try:
        return DEFAULT.header()
    except Exception:  # noqa: BLE001  # silent: attribution never fails a command
        return {}


def response_message(answer: dict[str, Any], default: str) -> str:
    rejection = answer.get("rejection") if isinstance(answer.get("rejection"), dict) else {}
    return str(answer.get("message") or rejection.get("message") or default)
