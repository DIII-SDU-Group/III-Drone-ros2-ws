"""fly_to_fixture never flies plain when its overview check fails (W7 n48-tf 2026-12-11)."""
from types import SimpleNamespace

from iii_drone_mcp.agent_tools import DroneAgentTools, ToolResult


def test_a_failing_overview_check_refuses_instead_of_flying_plain():
    tool = DroneAgentTools.__new__(DroneAgentTools)
    started = []
    tool.resolve_fixture_target = lambda **_kwargs: ToolResult(
        True, {"frame_id": "world", "x": 0.0, "y": 0.0, "z": 11.2, "yaw": 0.0}, "resolved")

    def broken_overview(**_kwargs):
        raise TimeoutError("overview service did not answer")

    tool.get_powerline_overview = broken_overview
    tool.start_operation = lambda name, **kwargs: started.append(name) or ToolResult(True, {}, "")
    tool.activate_custom_operation = lambda **_kwargs: ToolResult(True, {}, "")

    result = tool.fly_to_fixture(position_id="pos_over_corridor", activate_custom_operation=False)

    assert not result.success
    assert "not flying without the cable-aware check" in result.message
    assert started == []
