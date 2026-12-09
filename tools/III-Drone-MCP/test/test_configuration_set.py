"""The MCP's parameter writes go through the batch Apply as ``iii-mcp``."""

from __future__ import annotations

import json
from types import SimpleNamespace

from iii_drone_mcp import agent_tools
from iii_drone_mcp.agent_tools import DroneAgentTools, _typed_like


def test_values_take_the_type_in_force() -> None:
    assert _typed_like(1.5, "2") == 2.0 and isinstance(_typed_like(1.5, "2"), float)
    assert _typed_like(3, "4") == 4
    assert _typed_like(True, "false") is False
    assert _typed_like("auto", "manual") == "manual"
    assert _typed_like([1.0, 2.0], "[3.0, 4.0]") == [3.0, 4.0]
    assert _typed_like(1.5, 2.5) == 2.5


def test_set_is_a_batch_apply_named_iii_mcp() -> None:
    tools = DroneAgentTools.__new__(DroneAgentTools)
    sent = {}

    def call(client, request, timeout):
        if client == "yaml":
            return SimpleNamespace(yaml="/**:\n  ros__parameters:\n    /control/gain: 1.5\n")
        if client == "session":
            return SimpleNamespace(session_json=json.dumps({"revision": 7}))
        sent.update(json.loads(request.request_json))
        result = {"status": "committed", "revision": 8,
                  "results": [{"message": "applied, read back, and persisted"}]}
        return SimpleNamespace(success=True, message="", result_json=json.dumps(result))

    tools._call_service = call
    tools._get_parameter_yaml = "yaml"
    tools._get_configuration_session = "session"
    tools._apply_configuration = "apply"
    result = tools.configuration("set", parameter_name="/control/gain", value="2")
    assert result.success
    assert sent["operator_id"] == agent_tools.DroneAgentTools.MCP_OPERATOR_ID == "iii-mcp"
    assert sent["expected_revision"] == 7
    assert sent["edits"] == [{"node_id": "configuration", "name": "/control/gain", "value": 2.0}]
    refused = tools.configuration("set", parameter_name="/nope", value="1")
    assert not refused.success
