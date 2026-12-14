"""The deploy workflow's staging plan against the SIM world and the real 2026-12-08 line.

The overview capture hovers where the mmWave sensor sees every conductor. Two prechecks gate
how the workflow gets there, each mirroring Core:

- a cable-aware target must lie at least clearance + arrival tolerance + 1 mm from every stored
  conductor (validate_cable_aware_target_clearance; Core's CableAwareFlyToPositionManeuverServer);
- a straight leg may not pass a stored conductor closer than straight_path_min_cable_distance_m,
  or than its nearer end when an end is nearer (validate_direct_path_clearance; Core's
  FindStraightPathCableViolation).

SIM (hca_full_pylon_setup): the conductors hang 2.2-3.0 m above the ground, so the staging pose
under them lies inside the 2.0 m clearance on purpose. The cable-aware precheck refuses it, and
the workflow reaches it by a straight leg the guard admits: from the take-off hover at the start,
from the low entry side after the pylon survey. N86 SIM 2026-12-12 (int1, f3ec418): refused at
1.887 m < 2.101 m; the take-off leg passed 1.35 m from line 4 (start 1.36 m, target 1.89 m).

Real (2026-12-08 capture, RTK): the lowest conductor is 18.6 m above the take-off ground, so an
observation pose under the line at hover height is about 17 m from every conductor, far outside
the real profile's 2.701 m (2.5 m clearance + 0.2 m arrival tolerance + 1 mm). Neither
precheck constrains an overview capture there.
"""
import json
import math
from pathlib import Path

import pytest

from iii_drone_mcp.agent_tools import DroneAgentTools, ToolResult

GEOMETRY = Path(__file__).resolve().parents[1] / "config" / "hca_full_pylon_setup_geometry.json"

# Tracked defaults (src/III-Drone-Configuration/config/parameter_sets/<set>/tracked/default.yaml).
# SIM and HIL run the sim set; real and opti_track the real set.
SIM_PARAMETERS = {"cable_aware_clearance_m": 2.0, "reached_position_euclidean_distance_threshold": 0.1,
                  "straight_path_min_cable_distance_m": 1.0}
REAL_PARAMETERS = {"cable_aware_clearance_m": 2.5, "reached_position_euclidean_distance_threshold": 0.2,
                   "straight_path_min_cable_distance_m": 1.0}

# The real powerline overview stored 2026-12-08 14:12:24Z (flight-data/real/overviews), WGS84
# AMSL, and the EKF origin it was captured against (the take-off ground).
REAL_ORIGIN = (55.470206325183696, 10.329188222818917, -0.91409206390380859)
REAL_LINES = {
    194: (55.47016575398348, 10.329049790509471, 21.507891654968262),
    227: (55.47019659295065, 10.329063248116139, 19.824652671813965),
    232: (55.470167708184007, 10.329050642995009, 17.65120792388916),
    236: (55.470176335657307, 10.32905440782527, 24.628294944763184),
}
REAL_NORMAL_NORTH_EAST = (0.24011567234992981, -0.97074425220489502)


def _tools(lines, direction, parameters):
    tool = DroneAgentTools.__new__(DroneAgentTools)
    overview = {"stored_powerline": {
        "lines": [{"id": line_id, "pose": {"position": dict(zip("xyz", point))}} for line_id, point in lines],
        "projection_plane": {"normal": dict(zip("xyz", direction))},
    }}
    tool.get_powerline_overview = lambda **_kwargs: ToolResult(True, overview, "stored")
    tool._configured_double_parameter = lambda name, **_kwargs: (parameters[name.rsplit("/", 1)[-1]], True)
    return tool


# -- SIM ------------------------------------------------------------------------------------------

def _sim():
    geometry = json.loads(GEOMETRY.read_text(encoding="utf-8"))
    positions = {position["id"]: position["gazebo_ground_truth_pose"]
                 for section in ("drone_positions", "mission_start_positions", "demo_overview_positions")
                 for position in geometry[section] if position.get("gazebo_ground_truth_pose")}
    powerlines = geometry["ground_truth"]["powerlines"]
    axis = powerlines["aggregate"]["span_axis_unit_xy"]
    return geometry, positions, powerlines, (axis["x"], axis["y"], 0.0)


def _sim_overview_at(position_id):
    """What the mapper stores from that pose: each conductor where it crosses the pose's place
    along the span (the conductor samples are Gazebo world points, as the fixture's targets)."""
    _geometry, positions, powerlines, axis = _sim()
    pose = _point(positions[position_id])
    lines = []
    for index, conductor in enumerate(powerlines["conductors"], start=1):
        samples = [(s["x"], s["y"], s["z"]) for s in conductor["samples"]]
        along = [(s[0] - samples[0][0]) * axis[0] + (s[1] - samples[0][1]) * axis[1] for s in samples]
        here = (pose[0] - samples[0][0]) * axis[0] + (pose[1] - samples[0][1]) * axis[1]
        for (a, b), (sa, sb) in zip(zip(samples, samples[1:]), zip(along, along[1:])):
            if sa <= here <= sb:
                u = (here - sa) / (sb - sa)
                lines.append((index, tuple(a[k] + u * (b[k] - a[k]) for k in range(3))))
                break
    assert len(lines) == 4
    return lines, axis


def _point(pose):
    source = pose.get("position", pose)
    return (float(source["x"]), float(source["y"]), float(source["z"]))


def _xyz(point):
    return dict(zip("xyz", point))


def _sim_tools(parameters=SIM_PARAMETERS):
    lines, axis = _sim_overview_at("mid_corridor_taken_off_conductors_visible")
    return _tools(lines, axis, parameters)


def _sim_position(position_id):
    return _point(_sim()[1][position_id])


def _takeoff_hover():
    # The vehicle spawns at the Gazebo origin and the workflow takes off 2.0 m: N86's SIM run
    # started the staging leg at Gazebo (0.01, 0.03, 1.94).
    return (0.0, 0.0, 1.94)


def _target_clearance(tools, point):
    return tools.validate_cable_aware_target_clearance(**_xyz(point))


def test_sim_staging_pose_is_inside_the_clearance_and_its_refusal_names_the_rule_and_distances():
    staging = _sim_position("mid_corridor_taken_off_conductors_visible")
    refused = _target_clearance(_sim_tools(), staging)
    assert not refused.success
    assert refused.data["nearest_line"]["line_id"] == 4
    assert refused.data["nearest_distance_m"] == pytest.approx(1.89, abs=0.05)
    assert refused.data["required_distance_m"] == pytest.approx(2.101)
    assert "nearest line distance 1.8" in refused.message
    assert "required 2.1010 m (clearance 2.000 m + arrival tolerance 0.100 m" in refused.message


def test_sim_staging_is_reached_straight_from_the_takeoff_hover_as_the_guard_admits():
    leg = _sim_tools().validate_direct_path_clearance(
        start=_xyz(_takeoff_hover()), target=_xyz(_sim_position("mid_corridor_taken_off_conductors_visible")))
    assert leg.success, leg.message
    closest = leg.data["closest"]
    assert closest["line_id"] == 4
    assert closest["path_distance_m"] == pytest.approx(1.35, abs=0.1)
    assert closest["allowed_m"] == pytest.approx(1.0)


def test_sim_pylon_survey_legs_pass_the_cable_aware_precheck():
    tools = _sim_tools()
    over_corridor = _target_clearance(tools, _sim_position("pos_over_corridor"))
    assert over_corridor.success, over_corridor.message
    # 0.2-0.25 m above SIM's 2.101 m (2.29 m and 2.33 m in N86's SIM runs).
    assert over_corridor.data["nearest_distance_m"] == pytest.approx(2.32, abs=0.1)
    corridor_side = _target_clearance(tools, _sim_position("low_entry_side"))
    assert corridor_side.success, corridor_side.message
    assert corridor_side.data["nearest_distance_m"] > 4.5


def test_sim_return_to_the_staging_is_the_corridor_side_waypoint_then_a_straight_leg():
    tools = _sim_tools()
    staging = _xyz(_sim_position("mid_corridor_taken_off_conductors_visible"))
    # Straight down from over the corridor would pass the conductors: Core refuses it (N76).
    down = tools.validate_direct_path_clearance(start=_xyz(_sim_position("pos_over_corridor")), target=staging)
    assert not down.success
    assert down.data["closest"]["path_distance_m"] < 1.0
    # From the low entry side the leg comes no nearer than its target end.
    leg = tools.validate_direct_path_clearance(start=_xyz(_sim_position("low_entry_side")), target=staging)
    assert leg.success, leg.message
    assert leg.data["closest"]["path_distance_m"] >= leg.data["closest"]["end_distance_m"] - 1.0e-3


# -- real -----------------------------------------------------------------------------------------

def _real_local(lat, lon, alt):
    """The stored overview's frame about the EKF origin: x north, y west, z up (metres)."""
    earth_m = 6378137.0
    north = math.radians(lat - REAL_ORIGIN[0]) * earth_m
    east = math.radians(lon - REAL_ORIGIN[1]) * earth_m * math.cos(math.radians(REAL_ORIGIN[0]))
    return (north, -east, alt - REAL_ORIGIN[2])


def _real_tools():
    lines = [(line_id, _real_local(*position)) for line_id, position in REAL_LINES.items()]
    north, east = REAL_NORMAL_NORTH_EAST
    return _tools(lines, (north, -east, 0.0), REAL_PARAMETERS), dict(lines)


def _real_observation_pose(height_m):
    """Under the middle of the line's sideways spread at hover height."""
    _, lines = _real_tools()
    north, east = REAL_NORMAL_NORTH_EAST
    along = (north, -east)  # the line's direction in x north, y west
    across = (-along[1], along[0])
    offsets = [p[0] * across[0] + p[1] * across[1] for p in lines.values()]
    middle = (max(offsets) + min(offsets)) / 2.0
    return (middle * across[0], middle * across[1], height_m)


@pytest.mark.parametrize("height_m", [0.0, 1.35, 3.0])
def test_real_observation_pose_under_the_line_is_far_outside_the_real_clearance(height_m):
    tools, _lines = _real_tools()
    result = _target_clearance(tools, _real_observation_pose(height_m))
    assert result.success, result.message
    assert result.data["required_distance_m"] == pytest.approx(2.701)
    assert result.data["nearest_line"]["line_id"] == 232
    assert result.data["nearest_distance_m"] > 15.0


def test_real_capture_pose_of_2026_12_08_and_the_climb_to_hover_pass_both_prechecks():
    tools, _lines = _real_tools()
    ground = (0.0, 0.0, 0.0)  # stored on the ground at the EKF origin (flight-review-2026-12-08.md)
    capture = _target_clearance(tools, ground)
    assert capture.success, capture.message
    assert capture.data["nearest_distance_m"] > 18.0
    leg = tools.validate_direct_path_clearance(start=_xyz(ground), target=_xyz(_real_observation_pose(1.35)))
    assert leg.success, leg.message
    assert leg.data["closest"]["path_distance_m"] > 15.0
