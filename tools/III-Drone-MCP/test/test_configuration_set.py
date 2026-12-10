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


def test_set_is_a_batch_apply_named_iii_mcp(monkeypatch) -> None:
    # The simulated-only gate reads the live Runtime API's identity; the test
    # never depends on a runtime being up.
    monkeypatch.setattr(agent_tools.vehicle_safety, "simulated_only_refusal", lambda *args: None)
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


# What the configuration server's GetParameterYaml serves: its schema tree
# with the values in force (configuration_server_node._serialize_current_yaml).
SCHEMA_TREE_YAML = """
control:
  trajectory_interpolator:
    interpolation_max_velocity_m_s:
      type: float
      value: 0.45
      min: 0.05
      max: 5.0
    use_feedforward:
      type: bool
      value: true
perception:
  begin_running:
    type: bool
    value: false
    constant: true
"""


def _schema_tree_tools(sent: dict) -> DroneAgentTools:
    tools = DroneAgentTools.__new__(DroneAgentTools)

    def call(client, request, timeout):
        if client == "yaml":
            return SimpleNamespace(yaml=SCHEMA_TREE_YAML)
        if client == "session":
            return SimpleNamespace(session_json=json.dumps({"revision": 3}))
        sent.update(json.loads(request.request_json))
        return SimpleNamespace(success=True, message="", result_json=json.dumps({"status": "committed"}))

    tools._call_service = call
    tools._get_parameter_yaml = "yaml"
    tools._get_configuration_session = "session"
    tools._apply_configuration = "apply"
    tools._profile_evidence = lambda: "sim"
    return tools


def test_managed_parameters_are_read_from_the_servers_schema_tree() -> None:
    import yaml

    entries = agent_tools._managed_parameter_entries(yaml.safe_load(SCHEMA_TREE_YAML))
    assert entries["/control/trajectory_interpolator/interpolation_max_velocity_m_s"]["value"] == 0.45
    assert entries["/control/trajectory_interpolator/use_feedforward"]["type"] == "bool"
    assert entries["/perception/begin_running"]["constant"] is True
    assert "/control/trajectory_interpolator" not in entries
    flat = agent_tools._managed_parameter_entries({"/**": {"ros__parameters": {"/control/gain": 1.5}}})
    assert flat == {"/control/gain": {"value": 1.5}}
    assert agent_tools._managed_parameter_entries(None) == {}


def test_set_and_get_work_against_the_schema_tree(monkeypatch) -> None:
    monkeypatch.setattr(agent_tools.vehicle_safety, "simulated_only_refusal", lambda *args: None)
    sent: dict = {}
    tools = _schema_tree_tools(sent)
    name = "/control/trajectory_interpolator/interpolation_max_velocity_m_s"
    got = tools.configuration("get", parameter_name=name)
    assert got.success and got.data["value"] == 0.45 and got.data["type"] == "float"
    result = tools.configuration("set", parameter_name=name, value="2")
    assert result.success
    assert sent["edits"] == [{"node_id": "configuration", "name": name, "value": 2.0}]
    assert sent["expected_revision"] == 3
    assert not tools.configuration("set", parameter_name="/control/trajectory_interpolator", value="1").success
    assert not tools.configuration("get", parameter_name="/nope").success


def test_reads_wait_as_long_as_writes() -> None:
    # W7 runner item 3.5: a fresh iii-drone-mcp-call process on a loaded host
    # needed more than the 2 s that get allowed (set allowed 5 s).
    timeouts: list[float] = []
    tools = _schema_tree_tools({})
    inner = tools._call_service

    def call(client, request, timeout):
        timeouts.append(timeout)
        return inner(client, request, timeout)

    tools._call_service = call
    assert tools.configuration("get", parameter_name="/perception/begin_running").success
    assert tools.configuration("get_yaml").success
    assert timeouts == [agent_tools.CONFIGURATION_TIMEOUT_S] * 2
    assert agent_tools.CONFIGURATION_TIMEOUT_S >= 5.0
