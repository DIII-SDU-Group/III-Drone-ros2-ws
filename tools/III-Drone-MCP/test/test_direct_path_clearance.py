"""The straight-path check that lets a deliberately in-clearance target be flown directly.

It mirrors Core's straight-path conductor guard (FindStraightPathCableViolation): a straight leg
may not pass a stored conductor closer than straight_path_min_cable_distance_m, or than its
nearer end when an end is nearer.
"""
from iii_drone_mcp.agent_tools import DroneAgentTools, ToolResult


def _tools(conductors=((0.0, 5.0),), guard_m=1.0, normal=(1.0, 0.0, 0.0)):
    """Conductors along x at (y, z); the configured guard distance."""
    tool = DroneAgentTools.__new__(DroneAgentTools)
    overview = {"stored_powerline": {
        "lines": [{"id": index + 1, "pose": {"position": {"x": 0.0, "y": y, "z": z}}}
                  for index, (y, z) in enumerate(conductors)],
        "projection_plane": {"normal": {"x": normal[0], "y": normal[1], "z": normal[2]}},
    }}
    tool.get_powerline_overview = lambda **_kwargs: ToolResult(True, overview, "stored")
    tool._configured_double_parameter = lambda name, **_kwargs: (
        (guard_m, True) if name.endswith("straight_path_min_cable_distance_m") else (0.0, False))
    return tool


def test_a_climb_past_the_conductor_is_refused():
    # W7 n48-tf: from under the span to above it, straight through.
    result = _tools().validate_direct_path_clearance(
        start={"x": 0.0, "y": 0.3, "z": 1.0}, target={"x": 0.0, "y": 0.3, "z": 9.0})
    assert not result.success
    assert "0.30 m from line 1" in result.message
    assert "1.00 m straight-path guard" in result.message


def test_a_path_far_from_every_conductor_is_allowed_even_when_its_middle_is_nearest():
    # N76 int1 2026-12-12: low_entry_side to the staging passed 3.17 m from line 3, its ends
    # 4.69 m and 4.43 m away. The old rule (never nearer than the ends) refused it; Core's
    # guard admits it.
    tools = _tools(conductors=((0.0, 5.0),))
    result = tools.validate_direct_path_clearance(
        start={"x": 0.0, "y": -4.0, "z": 1.0}, target={"x": 0.0, "y": 4.0, "z": 1.0})
    assert result.success, result.message
    assert result.data["closest"]["path_distance_m"] < min(
        result.data["closest"]["start_distance_m"], result.data["closest"]["end_distance_m"])


def test_a_leg_inside_the_guard_may_not_pass_closer_than_its_nearer_end():
    # A sensing target 0.6 m under the conductor: approaching it is fine ...
    tools = _tools()
    approach = tools.validate_direct_path_clearance(
        start={"x": 0.0, "y": -3.0, "z": 4.4}, target={"x": 0.0, "y": 0.0, "z": 4.4})
    assert approach.success, approach.message
    # ... passing under the conductor closer than either end and than the guard is not.
    across = tools.validate_direct_path_clearance(
        start={"x": 0.0, "y": -3.0, "z": 4.2}, target={"x": 0.0, "y": 3.0, "z": 4.2})
    assert not across.success
    assert "0.80 m from line 1" in across.message


def test_the_guard_distance_is_the_configured_one_and_zero_disables_it():
    leg = {"start": {"x": 0.0, "y": -3.0, "z": 3.5}, "target": {"x": 0.0, "y": 3.0, "z": 3.5}}
    assert _tools(guard_m=1.0).validate_direct_path_clearance(**leg).success  # 1.5 m > 1.0 m
    refused = _tools(guard_m=2.0).validate_direct_path_clearance(**leg)
    assert not refused.success and "2.00 m straight-path guard" in refused.message
    disabled = _tools(guard_m=0.0).validate_direct_path_clearance(**leg)
    assert disabled.success and "disabled" in disabled.message


def test_the_conductor_direction_is_levelled_as_in_core():
    # A projection plane normal with a vertical part: Core levels it (ConductorLinesFromPowerline).
    tools = _tools(normal=(0.8, 0.0, 0.6))
    result = tools.validate_direct_path_clearance(
        start={"x": 0.0, "y": -3.0, "z": 3.5}, target={"x": 0.0, "y": 3.0, "z": 3.5})
    assert result.success, result.message
    assert result.data["powerline_direction"] == {"x": 1.0, "y": 0.0, "z": 0.0}
    assert abs(result.data["closest"]["path_distance_m"] - 1.5) < 1e-9


def test_a_missing_overview_refuses():
    tools = _tools()
    tools.get_powerline_overview = lambda **_kwargs: ToolResult(False, {}, "no stored overview")
    result = tools.validate_direct_path_clearance(
        start={"x": 0.0, "y": -3.0, "z": 1.0}, target={"x": 0.0, "y": -1.0, "z": 1.5})
    assert not result.success
