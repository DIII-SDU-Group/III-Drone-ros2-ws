"""MCP mission selection goes through the Runtime API (docs/arming-hold-audit-2026-12-09.md,
D3): POST /cli/commands with mission.catalog.select, never the executor's raw ROS service."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

from iii_drone_mcp import runtime_api
from iii_drone_mcp.agent_tools import DroneAgentTools

PACKAGE = Path(__file__).resolve().parents[1] / "iii_drone_mcp"


class _RuntimeApi:
    """A stand-in Runtime API: records the commands, answers with a canned response."""

    def __init__(self, answer: dict):
        self.requests: list[tuple[str, dict]] = []
        answer_bytes = json.dumps(answer).encode("utf-8")
        recorder = self.requests

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - http.server API
                length = int(self.headers.get("Content-Length", "0"))
                recorder.append((self.path, json.loads(self.rfile.read(length) or b"{}")))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(answer_bytes)))
                self.end_headers()
                self.wfile.write(answer_bytes)

            def log_message(self, *_args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def accepting_api():
    api = _RuntimeApi({
        "accepted": True,
        "message": "mission catalog selection applied: field-hover",
        "result": {
            "active_catalog_id": "field-hover",
            "active_entry_hash": "sha256:" + "b" * 64,
            "temporary_override": True,
            "warning": "EXPERIMENTAL mission",
        },
    })
    yield api
    api.close()


@pytest.fixture
def refusing_api():
    api = _RuntimeApi({
        "accepted": False,
        "message": "mission selection is not maintenance-safe: vehicle is not confirmed disarmed",
        "rejection": {"code": "forbidden", "message": "mission selection is not maintenance-safe: vehicle is not confirmed disarmed"},
    })
    yield api
    api.close()


def _select(**kwargs):
    # The tool uses no ROS: an instance without a node is enough.
    return DroneAgentTools.select_mission_catalog_entry(SimpleNamespace(), **kwargs)


def test_selection_is_the_runtime_api_command(accepting_api):
    result = _select(catalog_id="field-hover", runtime_api_url=accepting_api.url)

    assert result.success is True
    assert result.data["via"] == "runtime_api"
    assert result.data["active_catalog_id"] == "field-hover"
    assert result.data["warning"] == "EXPERIMENTAL mission"
    [(path, body)] = accepting_api.requests
    assert path == "/cli/commands"
    assert body["command_id"] == "mission.catalog.select"
    assert body["parameters"] == {"catalog_id": "field-hover"}
    assert body["client_label"] == "mcp"


def test_reset_to_the_default_is_the_runtime_api_default_selection(accepting_api):
    _select(use_default=True, runtime_api_url=accepting_api.url)
    [(_path, body)] = accepting_api.requests
    assert body["parameters"] == {"default": True}


def test_a_refusal_of_the_runtime_api_is_a_failed_tool_result_with_its_reason(refusing_api):
    result = _select(catalog_id="field-hover", runtime_api_url=refusing_api.url)
    assert result.success is False
    assert "not confirmed disarmed" in result.message


def test_an_unreachable_runtime_api_fails_without_a_ros_fallback():
    result = _select(catalog_id="field-hover", runtime_api_url="http://127.0.0.1:9", timeout_sec=2.0)
    assert result.success is False
    assert "Runtime API unavailable" in result.message


def test_the_runtime_api_url_defaults_to_the_environment(monkeypatch, accepting_api):
    monkeypatch.setenv("III_RUNTIME_API_URL", accepting_api.url)
    answer = runtime_api.command("mission.catalog.select", {"default": True})
    assert answer["accepted"] is True


def test_no_mcp_code_calls_the_raw_selection_service():
    offenders = [
        path.name
        for path in PACKAGE.glob("*.py")
        if "/mission/mission_executor/select_mission_catalog_entry" in path.read_text(encoding="utf-8")
        or "SelectMissionCatalogEntry" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []
