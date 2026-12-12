"""The MCP never opens the gripper outside the node's gate, never force-disarms a
real aircraft and never disarms one hanging on the cable with the gripper open."""

from types import MethodType, SimpleNamespace

import pytest

from iii_drone_mcp import vehicle_safety
from iii_drone_mcp.agent_tools import DroneAgentTools, ToolResult


def evidence(api_profile, env_profile=None, api_error=None):
    return vehicle_safety.ProfileEvidence(
        api_url="http://127.0.0.1:8765",
        api_profile=api_profile,
        api_error=api_error,
        env_profile=env_profile,
    )


def awareness(location, latched=None):
    return SimpleNamespace(drone_location=location, gripper_latched=latched, armed=True, on_cable_id=-1)


# -- profile evidence -----------------------------------------------------------


def test_profile_comes_from_the_runtime_api_identity():
    seen = []

    def fetch(url, timeout):
        seen.append((url, timeout))
        return {"runtime_id": "x", "profile": "simulation"}

    result = vehicle_safety.read_profile_evidence(
        url="http://pi:8765/", timeout_sec=1.5, environment={"III_SYSTEM_PROFILE": "sim"}, fetch=fetch
    )

    assert seen == [("http://pi:8765/identity", 1.5)]
    assert result.api_profile == "sim"
    assert result.env_profile == "sim"
    assert result.simulated is True


def test_an_unreadable_identity_is_not_a_simulation_whatever_the_environment_says():
    def fetch(url, timeout):
        raise RuntimeError("connection refused")

    result = vehicle_safety.read_profile_evidence(environment={"III_SYSTEM_PROFILE": "sim"}, fetch=fetch)

    assert result.api_profile is None
    assert result.simulated is False
    assert "connection refused" in result.describe()
    assert "may be real" in result.describe()


def test_an_identity_without_a_profile_is_unknown():
    result = vehicle_safety.read_profile_evidence(environment={}, fetch=lambda url, timeout: {"runtime_id": "x"})

    assert result.api_profile is None
    assert result.api_error == "the identity names no profile"
    assert result.simulated is False


@pytest.mark.parametrize(
    "api_profile, env_profile, simulated",
    [
        ("sim", None, True),
        ("hil", None, True),
        ("hil", "sim", True),
        ("real", None, False),
        ("opti_track", None, False),
        ("sim", "real", False),
        (None, "sim", False),
    ],
)
def test_only_a_provably_simulated_runtime_counts(api_profile, env_profile, simulated):
    assert evidence(api_profile, env_profile).simulated is simulated


# -- refusals -------------------------------------------------------------------


@pytest.mark.parametrize("profile", ["real", "opti_track", None])
def test_forced_disarm_is_refused_unless_simulated(profile):
    reason = vehicle_safety.forced_disarm_refusal(evidence(profile), "px4 disarm_direct force")

    assert reason is not None
    assert reason.startswith("px4 disarm_direct force refused")


@pytest.mark.parametrize("profile", ["sim", "hil"])
def test_forced_disarm_is_allowed_in_simulation(profile):
    assert vehicle_safety.forced_disarm_refusal(evidence(profile), "px4 disarm_direct force") is None


@pytest.mark.parametrize(
    "location, latched, refused",
    [
        (vehicle_safety.DRONE_LOCATION_ON_CABLE, False, True),
        (vehicle_safety.DRONE_LOCATION_ON_CABLE, None, True),
        (vehicle_safety.DRONE_LOCATION_ON_CABLE, True, False),
        (vehicle_safety.DRONE_LOCATION_UNKNOWN, True, True),
        (vehicle_safety.DRONE_LOCATION_ON_GROUND, False, False),
        (vehicle_safety.DRONE_LOCATION_IN_FLIGHT, False, False),
        (9, False, True),
    ],
)
def test_direct_disarm_of_a_real_aircraft_follows_cores_awareness(location, latched, refused):
    reason = vehicle_safety.direct_disarm_refusal(evidence("real"), awareness(location, latched), "px4 disarm")

    assert (reason is not None) is refused


def test_direct_disarm_without_awareness_is_refused_outside_simulation():
    reason = vehicle_safety.direct_disarm_refusal(evidence(None, api_error="timeout"), None, "px4 disarm")

    assert "was not received" in reason


def test_direct_disarm_is_not_gated_in_simulation():
    on_cable_open = awareness(vehicle_safety.DRONE_LOCATION_ON_CABLE, False)

    assert vehicle_safety.direct_disarm_refusal(evidence("sim"), on_cable_open, "px4 disarm") is None
    assert vehicle_safety.direct_disarm_refusal(evidence("hil"), None, "px4 disarm") is None


@pytest.mark.parametrize(
    "service",
    [
        "/payload/charger_gripper/bench_open",
        "/payload/charger_gripper/gripper_command",
        "payload/charger_gripper/bench_open",
        "/payload/charger_gripper",
    ],
)
def test_generic_service_calls_never_reach_the_gripper_node(service):
    assert vehicle_safety.service_call_refusal(service) is not None


def test_mission_intent_services_stay_callable():
    assert vehicle_safety.service_call_refusal("/mission/intents/trigger_recharge_now") is None
    assert vehicle_safety.service_call_refusal("/payload/charger_gripper_other") is None


# -- DroneAgentTools wiring -----------------------------------------------------


def _tools(profile, awareness_message=None):
    tools = object.__new__(DroneAgentTools)
    sent = []
    tools._profile_evidence = MethodType(lambda _self: evidence(profile), tools)
    tools._combined_drone_awareness = MethodType(lambda _self, timeout_sec=2.0: awareness_message, tools)

    def send_arm_disarm(_self, **kwargs):
        sent.append(kwargs)
        return ToolResult(True, {"armed": kwargs["arm"]}, "disarmed")

    def send_action(_self, client, goal, request, timeout_sec=None):
        sent.append({"request": request, "force_disarm": goal.force_disarm})
        return ToolResult(True, {}, request)

    tools._send_px4_arm_disarm = MethodType(send_arm_disarm, tools)
    tools._send_action = MethodType(send_action, tools)
    tools._mode_executor = object()
    return tools, sent


@pytest.mark.parametrize("profile", ["real", "opti_track", None])
def test_px4_disarm_direct_force_is_refused_on_a_real_aircraft(profile):
    tools, sent = _tools(profile, awareness(vehicle_safety.DRONE_LOCATION_ON_GROUND))

    result = tools.px4("disarm_direct", force=True)

    assert result.success is False
    assert result.data["refused"] is True
    assert "forced disarm" in result.message
    assert sent == []


def test_px4_disarm_direct_force_is_sent_in_sim():
    tools, sent = _tools("sim")

    result = tools.px4("disarm_direct", force=True)

    assert result.success is True
    assert sent[0]["force"] is True and sent[0]["arm"] is False


def test_px4_disarm_direct_on_the_cable_with_an_open_gripper_is_refused():
    tools, sent = _tools("real", awareness(vehicle_safety.DRONE_LOCATION_ON_CABLE, False))

    result = tools.px4("disarm_direct")

    assert result.success is False
    assert "on the cable" in result.message
    assert sent == []


def test_px4_disarm_direct_of_a_perched_aircraft_with_a_latched_gripper_is_sent():
    tools, sent = _tools("real", awareness(vehicle_safety.DRONE_LOCATION_ON_CABLE, True))

    result = tools.px4("disarm_direct")

    assert result.success is True
    assert sent[0]["force"] is False


def test_px4_mavsdk_disarm_is_gated_too():
    tools, _sent = _tools("opti_track", None)

    result = tools.px4("disarm")

    assert result.success is False
    assert "was not received" in result.message


@pytest.mark.parametrize("profile", ["real", "opti_track", None])
def test_px4_forced_arm_is_refused_unless_simulated(profile):
    tools, sent = _tools(profile)

    result = tools.px4("arm_direct", force=True)

    assert result.success is False
    assert result.data["refused"] is True
    assert "arm_direct force refused" in result.message and "forced arm" in result.message
    assert sent == []


def test_px4_plain_arm_direct_and_sim_forced_arm_are_sent():
    tools, sent = _tools("real")
    assert tools.px4("arm_direct").success is True
    sim_tools, sim_sent = _tools("sim")
    assert sim_tools.px4("arm_direct", force=True).success is True
    assert sent[0]["arm"] is True and sent[0]["force"] is False
    assert sim_sent[0]["force"] is True


@pytest.mark.parametrize("profile", ["real", "opti_track", None])
def test_px4_set_param_is_refused_unless_simulated(profile, monkeypatch):
    tools, _sent = _tools(profile)
    clients = []
    monkeypatch.setattr(
        "iii_drone_mcp.agent_tools.Px4CommandClient", lambda *args, **kwargs: clients.append(args) or None
    )

    result = tools.px4("set_param", param_name="COM_RC_IN_MODE", param_value=4)

    assert result.success is False
    assert result.data["refused"] is True
    assert "set_param refused" in result.message and "iii px4 param-baseline" in result.message
    assert clients == []  # no MAVLink connection was made


def test_px4_set_param_passes_the_gate_in_simulation(monkeypatch):
    tools, _sent = _tools("hil")
    tools._px4_system_address = "udp://:14540"
    written = []

    class FakeClient:
        def __init__(self, address):
            pass

        async def connect(self):
            pass

        async def set_param_mavsdk(self, name, value, param_type=None):
            written.append((name, value))
            return {"param_name": name, "param_value": value}

        async def close_async(self):
            pass

    monkeypatch.setattr("iii_drone_mcp.agent_tools.Px4CommandClient", FakeClient)

    result = tools.px4("set_param", param_name="SIM_BAT_RESET", param_value=3)

    assert result.success is True
    assert written == [("SIM_BAT_RESET", 3.0)]


@pytest.mark.parametrize("profile", ["real", "opti_track", None])
def test_executor_force_disarm_is_refused_on_a_real_aircraft(profile):
    tools, sent = _tools(profile)

    result = tools.mission_executor_action("disarm", force_disarm=True)

    assert result.success is False
    assert "force_disarm refused" in result.message
    assert sent == []


def test_executor_plain_disarm_and_sim_force_disarm_are_sent():
    tools, sent = _tools("real")
    assert tools.mission_executor_action("disarm").success is True

    sim_tools, sim_sent = _tools("hil")
    assert sim_tools.mission_executor_action("disarm", force_disarm=True).success is True

    assert sent == [{"request": "disarm", "force_disarm": False}]
    assert sim_sent == [{"request": "disarm", "force_disarm": True}]


def test_set_bool_service_refuses_the_gripper_namespace_before_creating_a_client():
    tools = object.__new__(DroneAgentTools)
    tools.node = SimpleNamespace(create_client=lambda *args: pytest.fail("no client may be created"))

    result = tools.set_bool_service(service_name="/payload/charger_gripper/bench_open", value=True)

    assert result.success is False
    assert "iii payload gripper open --bench" in result.message


def _gripper_tools(code, message):
    from iii_drone_mcp import agent_tools

    tools = object.__new__(DroneAgentTools)
    requests = []
    overrides = []
    tools._gripper = object()
    tools.overrides = overrides

    def call_service(_self, client, request, timeout_sec):
        requests.append(request.gripper_command)
        overrides.append(request.operator_override)
        return SimpleNamespace(gripper_command_response=code, message=message)

    tools._call_service = MethodType(call_service, tools)
    tools._gripper_commanded_state = MethodType(
        lambda _self, timeout_sec: {"command": "close", "board_status": "closed", "board_frame_age_s": 0.4, "last_refusal_reason": message or None},
        tools,
    )
    return tools, requests, agent_tools.GripperCommand


def test_gripper_open_reports_the_nodes_refusal():
    tools, requests, srv = _gripper_tools(4, "OPEN refused: PX4 reports the aircraft disarmed")

    result = tools.gripper("open")

    assert requests == [srv.Request.GRIPPER_COMMAND_OPEN]
    assert result.success is False
    assert result.data["response"] == 4
    assert result.data["response_name"] == "REFUSED"
    assert result.data["message"] == "OPEN refused: PX4 reports the aircraft disarmed"
    assert result.data["gripper_commanded"]["command"] == "close"
    assert result.message == "gripper open REFUSED: OPEN refused: PX4 reports the aircraft disarmed"


def test_gripper_close_success_names_the_response():
    tools, requests, srv = _gripper_tools(0, "")

    result = tools.gripper("close")

    assert requests == [srv.Request.GRIPPER_COMMAND_CLOSE]
    assert result.success is True
    assert result.data["response_name"] == "SUCCESS"
    assert result.message == "gripper close: SUCCESS"


def test_gripper_error_when_the_board_link_is_down():
    tools, _requests, _srv = _gripper_tools(2, "no fresh frame from the charger/gripper board")

    result = tools.gripper("open")

    assert result.success is False
    assert result.data["response_name"] == "ERROR"
    assert "no fresh frame" in result.message


@pytest.mark.parametrize("command", ["open", "close"])
def test_the_mcp_never_sends_the_guis_operator_override(command):
    # payload.gripper meets the node's OPEN gate: GripperCommand.operator_override
    # (the GUI's alone) stays false.
    tools, requests, _srv = _gripper_tools(4 if command == "open" else 0, "")
    tools.gripper(command)
    assert len(requests) == 1 and tools.overrides == [False]


def test_cli_children_are_marked_as_an_agent_tool_without_stdin(monkeypatch):
    import subprocess

    captured = {}

    def run(command, **kwargs):
        captured.update(kwargs)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", run)
    tools = object.__new__(DroneAgentTools)

    tools._run_tool_command(["iii", "system", "status"], timeout_sec=1.0)

    assert captured["env"]["III_AGENT_TOOL"] == "iii-drone-mcp"
    assert captured["stdin"] is subprocess.DEVNULL


# -- configuration writes and lifecycle commands (arming audit D1, F2) -----------------


@pytest.mark.parametrize("profile", ["real", "opti_track", None])
@pytest.mark.parametrize("command", ["set", "load"])
def test_configuration_writes_are_refused_unless_simulated(profile, command):
    """The MCP's direct server calls would bypass the Runtime API's permission gate."""
    tools, _sent = _tools(profile)
    calls = []
    tools._call_service = MethodType(lambda _self, *args, **kwargs: calls.append(args), tools)

    result = tools.configuration(command, file="x.yaml", parameter_name="/control/gains/p", value=1.0)

    assert result.success is False and result.data["refused"] is True
    assert f"configuration {command} refused" in result.message and "permission gate" in result.message
    assert calls == []


def test_configuration_reads_and_saves_are_not_gated():
    tools, _sent = _tools("real")
    tools._get_parameter_yaml = object()
    tools._call_service = MethodType(lambda _self, *args, **kwargs: SimpleNamespace(yaml="a: 1"), tools)
    assert tools.configuration("get_yaml").success is True


class _Commands:
    def __init__(self):
        self.commands = []

    def __call__(self, _self, command, **kwargs):
        self.commands.append(list(command))
        return ToolResult(True, {"returncode": 0}, "ok")


@pytest.mark.parametrize(
    ("command", "extra", "tail"),
    [
        ("stop", {}, ["stop", "--confirm", "--non-interactive", "--force"]),
        ("restart", {"cold": True}, ["restart", "--confirm", "--non-interactive", "--cold", "--force"]),
        ("shutdown", {}, ["shutdown", "--confirm", "--non-interactive", "--force"]),
        ("daemon_restart", {}, ["daemon", "restart", "--confirm", "--non-interactive", "--force"]),
        ("service_restart", {"entity_id": "micro_ros_agent"},
         ["service", "restart", "micro_ros_agent", "--confirm", "--non-interactive", "--force"]),
    ],
)
def test_system_force_reaches_the_cli(command, extra, tail):
    """The daemon decides the in-flight refusal; the MCP only passes --force through."""
    tools = object.__new__(DroneAgentTools)
    tools._iii_cli_path = "iii"
    run = _Commands()
    tools._run_tool_command = MethodType(run, tools)

    tools.system(command, force=True, **extra)
    tools.system(command, **extra)

    assert run.commands[0][-len(tail):] == tail
    assert "--force" not in run.commands[1]
