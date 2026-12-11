"""The straight-path check that lets a deliberately in-clearance target be flown directly."""
from iii_drone_mcp.agent_tools import DroneAgentTools, ToolResult


def _tools(conductor_z=5.0):
    tool = DroneAgentTools.__new__(DroneAgentTools)
    overview = {"stored_powerline": {
        "lines": [{"id": 1, "pose": {"position": {"x": 0.0, "y": 0.0, "z": conductor_z}}}],
        "projection_plane": {"normal": {"x": 1.0, "y": 0.0, "z": 0.0}},
    }}
    tool.get_powerline_overview = lambda **_kwargs: ToolResult(True, overview, "stored")
    return tool


def test_a_climb_past_the_conductor_is_refused():
    # W7 n48-tf: from under the span to above it, straight through.
    result = _tools().validate_direct_path_clearance(
        start={"x": 0.0, "y": 0.3, "z": 1.0}, target={"x": 0.0, "y": 0.3, "z": 9.0})
    assert not result.success
    assert "nearer than its ends" in result.message


def test_a_path_that_stays_as_far_as_its_ends_is_allowed():
    # Under the conductor, moving towards a sensing position below it: never nearer than the target.
    result = _tools().validate_direct_path_clearance(
        start={"x": 0.0, "y": -3.0, "z": 1.0}, target={"x": 0.0, "y": -1.0, "z": 1.5})
    assert result.success, result.message
