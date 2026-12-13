import math
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

import pytest

from iii_drone_mcp.agent_tools import ToolResult
from iii_drone_mcp.mission_deploy_workflow import (
    DEFAULT_INSPECTION_MISSION_START_POSITION_ID,
    MissionDeployWorkflow,
    build_parser,
)


def _workflow(tmp_path):
    args = build_parser().parse_args(
        [
            "--artifact-dir",
            str(tmp_path),
            "--status-path",
            str(tmp_path / "status.json"),
        ]
    )
    args.pid = 1
    return MissionDeployWorkflow(args)


def test_deploy_workflow_accepts_explicit_px4_mavlink_endpoint(tmp_path):
    args = build_parser().parse_args(
        [
            "--artifact-dir",
            str(tmp_path),
            "--status-path",
            str(tmp_path / "status.json"),
            "--px4-system-address",
            "udpin://0.0.0.0:14551",
        ]
    )

    assert args.px4_system_address == "udpin://0.0.0.0:14551"


def test_deploy_workflow_uses_profile_px4_endpoint_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("III_PX4_SYSTEM_ADDRESS", "udpin://0.0.0.0:14542")

    args = build_parser().parse_args(
        [
            "--artifact-dir",
            str(tmp_path),
            "--status-path",
            str(tmp_path / "status.json"),
        ]
    )

    assert args.px4_system_address == "udpin://0.0.0.0:14542"


def test_deploy_workflow_accepts_remote_runtime_api_endpoint(tmp_path):
    args = build_parser().parse_args(
        [
            "--artifact-dir",
            str(tmp_path),
            "--status-path",
            str(tmp_path / "status.json"),
            "--runtime-api-url",
            "http://192.168.1.251:8765",
        ]
    )

    assert args.runtime_api_url == "http://192.168.1.251:8765"


def test_optional_workflow_step_records_callback_exception_without_aborting(tmp_path):
    workflow = _workflow(tmp_path)

    result = workflow._step(
        "optional_status",
        lambda: (_ for _ in ()).throw(TimeoutError("status unavailable")),
        required=False,
    )

    assert result.success is False
    assert workflow.steps[-1]["state"] == "unavailable"
    assert "TimeoutError" in workflow.steps[-1]["data"]["exception"]


def test_deploy_workflow_selects_catalog_ids_and_rejects_legacy_path_option(tmp_path):
    workflow = _workflow(tmp_path)
    workflow.args.mission_mode = "reach_cable"
    calls = []
    tools = SimpleNamespace(
        system=lambda *args, **kwargs: ToolResult(True, {"args": args, "kwargs": kwargs}, "started"),
        mission_status=lambda **_kwargs: ToolResult(True, {"active_catalog_id": "inspection-production"}, "status"),
        select_mission_catalog_entry=lambda **kwargs: (
            calls.append(kwargs)
            or ToolResult(True, {"active_catalog_id": kwargs["catalog_id"]}, "selected")
        ),
    )
    workflow._step = lambda _name, callback, required=True: callback()
    workflow._select_mission_catalog_if_requested(tools)
    assert calls == [
        {
            "catalog_id": "reach-charge-leave-experimental",
            "use_default": False,
            "timeout_sec": 30.0,
        }
    ]

    with pytest.raises(SystemExit):
        build_parser().parse_args(
            [
                "--artifact-dir", str(tmp_path),
                "--status-path", str(tmp_path / "status.json"),
                "--mission-specification-file", "/tmp/mission.yaml",
            ]
        )


def test_deploy_workflow_default_selection_is_explicit_and_active_id_is_noop(tmp_path):
    workflow = _workflow(tmp_path)
    workflow.args.use_default_mission_catalog = True
    calls = []
    tools = SimpleNamespace(
        system=lambda *args, **kwargs: ToolResult(True, {}, "started"),
        select_mission_catalog_entry=lambda **kwargs: calls.append(kwargs) or ToolResult(True, {}, "default"),
    )
    workflow._step = lambda _name, callback, required=True: callback()
    workflow._select_mission_catalog_if_requested(tools)
    assert calls == [{"catalog_id": "", "use_default": True, "timeout_sec": 30.0}]

    workflow = _workflow(tmp_path / "active")
    workflow.args.mission_catalog_id = "inspection-production"
    calls.clear()
    tools = SimpleNamespace(
        system=lambda *args, **kwargs: ToolResult(True, {}, "started"),
        mission_status=lambda **_kwargs: ToolResult(True, {"active_catalog_id": "inspection-production"}, "status"),
        select_mission_catalog_entry=lambda **kwargs: calls.append(kwargs) or ToolResult(True, {}, "selected"),
    )
    workflow._step = lambda _name, callback, required=True: callback()
    workflow._select_mission_catalog_if_requested(tools)
    assert calls == []


def test_active_mission_executor_does_not_trigger_redundant_selected_node_start(tmp_path):
    workflow = _workflow(tmp_path)
    calls = []
    tools = SimpleNamespace(
        system=lambda command, **kwargs: (
            calls.append((command, kwargs))
            or ToolResult(
                True,
                {"stdout": "Managed nodes:\\n  mission_executor: active\\n"},
                "status",
            )
        )
    )

    result = workflow._ensure_mission_executor_active(tools)

    assert result.success is True
    assert result.data["already_active"] is True
    assert calls == [("status", {"timeout_sec": 10.0})]


def test_active_custom_operation_does_not_trigger_redundant_selected_node_start(tmp_path):
    workflow = _workflow(tmp_path)
    calls = []
    tools = SimpleNamespace(
        system=lambda command, **kwargs: (
            calls.append((command, kwargs))
            or ToolResult(
                True,
                {"stdout": "Managed nodes:\n  custom_operation: active\n"},
                "status",
            )
        )
    )

    result = workflow._ensure_system_entity_active(tools, "custom_operation")

    assert result.success is True
    assert result.data["already_active"] is True
    assert result.data["entity_id"] == "custom_operation"
    assert calls == [("status", {"timeout_sec": 10.0})]


def test_prearm_external_mode_readiness_refreshes_stale_custom_operation_registration(tmp_path):
    workflow = _workflow(tmp_path)
    masks = iter([0, 1 << 27])
    refresh_calls = []
    operation_status = ToolResult(
        True,
        {"status": SimpleNamespace(data='{"mode_id":27}')},
        "CustomOperation status ready",
    )

    tools = SimpleNamespace(
        _wait_custom_operation_status=lambda **_kwargs: operation_status,
        px4_safety=lambda **_kwargs: ToolResult(
            True,
            {"ros": {"vehicle_status": {"can_set_nav_states_mask": next(masks), "nav_state": 4}}},
            "PX4 safety ok",
        ),
        system=lambda command, **kwargs: (
            refresh_calls.append((command, kwargs))
            or ToolResult(True, {}, "custom operation restarted")
        ),
    )

    workflow._ensure_custom_operation_mode_settable(tools, "prearm")

    assert refresh_calls == [
        (
            "restart",
            {
                "entity_id": "custom_operation",
                "include_dependencies": False,
                "cold": False,
                "timeout_sec": 180.0,
            },
        )
    ]
    assert workflow.steps[-1]["state"] == "succeeded"
    assert workflow.steps[-1]["data"]["attempts"][-1]["settable"] is True


def test_mission_mode_readiness_refreshes_stale_mission_executor_registration(tmp_path):
    workflow = _workflow(tmp_path)
    readiness = iter(
        [
            ToolResult(False, {"mission_mode_id": 23, "settable": False}, "not registered"),
            ToolResult(True, {"mission_mode_id": 23, "settable": True}, "registered"),
        ]
    )
    calls = []
    tools = SimpleNamespace(
        mission_mode_readiness=lambda **kwargs: (
            calls.append(("readiness", kwargs)) or next(readiness)
        ),
        system=lambda command, **kwargs: (
            calls.append((command, kwargs)) or ToolResult(True, {}, "restarted")
        ),
    )
    workflow._select_mission_catalog_if_requested = lambda _tools: calls.append(("catalog", {}))

    workflow._ensure_mission_mode_settable(tools)

    assert calls[0][0] == "readiness"
    assert calls[1] == (
        "restart",
        {
            "entity_id": "mission_executor",
            "include_dependencies": False,
            "cold": False,
            "timeout_sec": 180.0,
        },
    )
    assert calls[2][0] == "readiness"
    assert calls[3] == ("catalog", {})
    assert workflow.steps[-1]["state"] == "succeeded"


def test_takeoff_workflow_uses_target_resolved_direct_px4_commands(tmp_path):
    workflow = _workflow(tmp_path)
    calls = []
    tools = SimpleNamespace(
        px4=lambda command, **kwargs: calls.append((command, kwargs)) or ToolResult(True, {}, command),
        px4_health=lambda **_kwargs: ToolResult(True, {}, "healthy"),
    )
    workflow._wait_takeoff_mode_exit = lambda _tools: ToolResult(True, {}, "mode exited")
    workflow._px4_command_with_retries = lambda _tools, command, **kwargs: (
        calls.append((command, kwargs)) or ToolResult(True, {}, command)
    )

    workflow._takeoff_if_needed(tools, {"armed": False, "in_air": False})

    assert ("arm_direct", {
        "timeout_sec": workflow.args.px4_timeout_sec,
        "postcondition_timeout_sec": workflow.args.px4_timeout_sec,
        "health_stable_sec": workflow.args.arm_health_stable_sec,
    }) in calls
    assert ("takeoff_direct", {
        "timeout_sec": workflow.args.px4_timeout_sec,
        "postcondition_timeout_sec": workflow.args.px4_timeout_sec,
        "takeoff_altitude_m": workflow.args.takeoff_altitude,
        "rearm_after_auto_disarm": True,
    }) in calls


def test_takeoff_of_an_already_armed_vehicle_does_not_rearm(tmp_path):
    workflow = _workflow(tmp_path)
    calls = []
    tools = SimpleNamespace(
        px4=lambda command, **kwargs: calls.append((command, kwargs)) or ToolResult(True, {}, command),
        px4_health=lambda **_kwargs: ToolResult(True, {}, "healthy"),
    )
    workflow._wait_takeoff_mode_exit = lambda _tools: ToolResult(True, {}, "mode exited")
    workflow._px4_command_with_retries = lambda _tools, command, **kwargs: (
        calls.append((command, kwargs)) or ToolResult(True, {}, command)
    )

    workflow._takeoff_if_needed(tools, {"armed": True, "in_air": False})

    assert [command for command, _ in calls] == ["takeoff_direct"]
    assert calls[0][1]["rearm_after_auto_disarm"] is False


def test_resilient_status_prefers_ros_truth_over_stale_mavsdk_status(tmp_path):
    workflow = _workflow(tmp_path)
    tools = SimpleNamespace(
        px4_safety=lambda **_kwargs: ToolResult(
            True,
            {
                "mavsdk": {
                    "available": True,
                    "status": {"armed": False, "in_air": False},
                },
                "ros": {
                    "available": True,
                    "vehicle_status": {
                        "arming_state": 2,
                        "nav_state": 27,
                        "failsafe": False,
                    },
                    "land_detected": {"landed": False},
                },
                "derived": {
                    "armed": True,
                    "in_air": True,
                    "flight_mode": "HOLD",
                    "nav_state": 27,
                    "failsafe": False,
                    "unexpected_recovery": False,
                },
            },
            "PX4 safety ok",
        )
    )

    result = workflow._px4_status_resilient(tools)

    assert result.success is True
    assert result.data["armed"] is True
    assert result.data["in_air"] is True
    assert result.data["arming_state"] == 2
    assert result.data["landed"] is False
    assert result.data["source"] == "px4_safety_reconciled"


def test_gazebo_fixture_altitude_is_not_overwritten_by_ros_ground_estimate(tmp_path):
    workflow = _workflow(tmp_path)
    target = {
        "position_id": "low_entry_side",
        "frame_id": "world",
        "x": 0.1,
        "y": 0.2,
        "z": 0.746464,
        "yaw": 0.0,
        "gazebo_ground_truth_pose": {"x": 1.0, "y": 2.0, "z": 1.669073, "yaw": 0.0},
    }
    interfaces_msg = ModuleType("iii_drone_interfaces.msg")
    interfaces_msg.CombinedDroneAwareness = object
    tools = SimpleNamespace(
        _take_message=lambda *_args, **_kwargs: SimpleNamespace(ground_altitude_estimate=0.209338)
    )

    with patch.dict(sys.modules, {"iii_drone_interfaces.msg": interfaces_msg}):
        adjusted = workflow._adjust_target_altitude_for_ground_estimate(
            tools, target, label="mission_start"
        )

    assert adjusted["z"] == pytest.approx(target["z"])
    assert "z_adjusted_to_ground_estimate" not in adjusted


def test_gazebo_staging_fixture_altitude_is_not_clamped_before_dispatch(tmp_path):
    workflow = _workflow(tmp_path)
    fixture = {
        "position_id": "staging_fixture",
        "frame_id": "world",
        "x": 1.0,
        "y": 2.0,
        "z": 0.3,
        "yaw": 0.0,
        "gazebo_ground_truth_pose": {"x": 4.0, "y": 5.0, "z": 0.6, "yaw": 0.1},
    }
    workflow.args.position_id = fixture["position_id"]
    workflow.args.minimum_staging_z = 0.5
    workflow._target_from_geometry = lambda *_args, **_kwargs: dict(fixture)

    target = workflow._target(SimpleNamespace())

    assert target["z"] == pytest.approx(0.3)
    assert "z_adjusted_to_minimum" not in target


def test_ros_only_target_still_observes_ground_clearance(tmp_path):
    workflow = _workflow(tmp_path)
    target = {"frame_id": "world", "x": 0.1, "y": 0.2, "z": 0.5, "yaw": 0.0}
    interfaces_msg = ModuleType("iii_drone_interfaces.msg")
    interfaces_msg.CombinedDroneAwareness = object
    tools = SimpleNamespace(
        _take_message=lambda *_args, **_kwargs: SimpleNamespace(ground_altitude_estimate=0.2)
    )

    with patch.dict(sys.modules, {"iii_drone_interfaces.msg": interfaces_msg}):
        adjusted = workflow._adjust_target_altitude_for_ground_estimate(
            tools, target, label="staging"
        )

    assert adjusted["z"] == pytest.approx(1.23)
    assert adjusted["z_adjusted_to_ground_estimate"] is True


def test_gazebo_pose_verification_includes_altitude(tmp_path):
    workflow = _workflow(tmp_path)
    target = {
        "frame_id": "world",
        "x": 0.1,
        "y": 0.2,
        "z": 0.7,
        "yaw": 0.0,
        "gazebo_ground_truth_pose": {"x": 1.0, "y": 2.0, "z": 1.7, "yaw": 0.0},
    }
    tools = SimpleNamespace(_lookup_world_drone_pose=lambda **_kwargs: dict(target))
    workflow._current_gazebo_drone_pose = lambda _tools: {
        "x": 1.0,
        "y": 2.0,
        "z": 2.7,
        "yaw": 0.0,
    }

    workflow.args.position_timeout_sec = 0.5
    clock = _Clock()
    tools._vehicle_deadline = lambda seconds: _DeadlineWithNow(clock, seconds)
    with patch("iii_drone_mcp.mission_deploy_workflow.time.sleep", clock.sleep):
        result = workflow._wait_pose_at_target(tools, target)

    assert result.success is False
    assert result.data["gazebo_position_error_m"] == pytest.approx(1.0)


def test_fixture_xy_mapping_does_not_inherit_estimator_heading_error(tmp_path):
    workflow = _workflow(tmp_path)
    tools = SimpleNamespace(
        _lookup_world_drone_pose=lambda **_kwargs: {
            "x": 10.0,
            "y": 20.0,
            "z": 3.0,
            "yaw": -1.0,
        }
    )
    workflow._current_gazebo_drone_pose = lambda _tools: {
        "x": 1.0,
        "y": 2.0,
        "z": 4.0,
        "yaw": 0.5,
    }

    mapped = workflow._map_gazebo_pose_to_live_ros_world(
        tools,
        {"x": 4.0, "y": 6.0, "z": 9.0, "yaw": 0.7},
    )

    assert mapped["x"] == pytest.approx(14.0)
    assert mapped["y"] == pytest.approx(17.0)
    assert mapped["z"] == pytest.approx(8.0)
    assert mapped["yaw"] == pytest.approx(-0.8)
    assert mapped["live_mapping"]["position_yaw_offset"] == pytest.approx(-math.pi / 2.0)


def test_gazebo_pose_uses_bridged_ground_truth_when_local_gazebo_is_unavailable(tmp_path):
    workflow = _workflow(tmp_path)
    expected = {"x": 1.0, "y": 2.0, "z": 3.0, "yaw": 0.4, "source": "bridged"}
    tools = SimpleNamespace(
        gazebo=lambda *_args, **_kwargs: ToolResult(False, message="gz executable unavailable"),
        _lookup_simulation_ground_truth_drone_pose=lambda **_kwargs: dict(expected),
    )

    assert workflow._current_gazebo_drone_pose(tools) == expected


def test_gazebo_pose_uses_bridged_ground_truth_when_gazebo_query_throws(tmp_path):
    workflow = _workflow(tmp_path)
    expected = {"x": 1.0, "y": 2.0, "z": 3.0, "yaw": 0.4, "source": "bridged"}
    tools = SimpleNamespace(
        gazebo=lambda *_args, **_kwargs: (_ for _ in ()).throw(FileNotFoundError("gz")),
        _lookup_simulation_ground_truth_drone_pose=lambda **_kwargs: dict(expected),
    )

    assert workflow._current_gazebo_drone_pose(tools) == expected


def test_inspection_mission_start_uses_cable_aware_flight_without_direct_fallback(tmp_path):
    workflow = _workflow(tmp_path)
    workflow.args.mission_mode = "inspection_demo"

    assert workflow._mission_start_fly_operation() == (
        "cable_aware_fly_to_position",
        "start_cable_aware_fly_to_mission_start_position",
        "wait_cable_aware_fly_to_mission_start_position",
    )


def test_inspection_defaults_to_first_class_outside_corridor_mission_start_fixture(tmp_path):
    workflow = _workflow(tmp_path)
    workflow.args.mission_mode = "inspection_demo"
    workflow.args.position_id = "mid_corridor_taken_off_conductors_visible"
    workflow.args.mission_start_position_id = ""
    expected = {
        "position_id": DEFAULT_INSPECTION_MISSION_START_POSITION_ID,
        "frame_id": "world",
        "x": 1.0,
        "y": 2.0,
        "z": 0.6,
        "yaw": 0.0,
    }
    workflow._target_from_geometry = lambda position_id, **_kwargs: (
        dict(expected) if position_id == DEFAULT_INSPECTION_MISSION_START_POSITION_ID else None
    )

    assert workflow._mission_start_target(SimpleNamespace()) == expected
    assert DEFAULT_INSPECTION_MISSION_START_POSITION_ID == "low_entry_side"


def test_powerline_overview_is_refreshed_after_long_pylon_survey(tmp_path):
    workflow = _workflow(tmp_path)
    calls = []
    tools = SimpleNamespace(
        pl_mapper=lambda command, **kwargs: (
            calls.append(("mapper", command, kwargs))
            or ToolResult(True, {}, "mapper restarted")
        )
    )
    workflow._wait_powerline_lines_with_retries = lambda _tools: (
        calls.append(("lines",)) or ToolResult(True, {"line_count": 4}, "lines ready")
    )
    workflow._store_powerline_overview_with_retries = lambda _tools: (
        calls.append(("store",)) or ToolResult(True, {}, "overview stored")
    )

    workflow._refresh_powerline_overview_after_pylon_survey(tools)

    assert calls == [
        ("mapper", "start", {"reset": True, "timeout_sec": 3.0}),
        ("lines",),
        ("store",),
    ]
    assert [step["name"] for step in workflow.steps[-3:]] == [
        "restart_pl_mapper_after_pylon_survey",
        "wait_powerline_lines_after_pylon_survey",
        "refresh_powerline_overview_after_pylon_survey",
    ]


def test_pylon_survey_hands_control_to_px4_hold_before_refreshing_overview(tmp_path):
    workflow = _workflow(tmp_path)
    calls = []
    tools = SimpleNamespace(
        px4=lambda command, **kwargs: (
            calls.append(("px4", command, kwargs))
            or ToolResult(True, {"nav_state": 4}, "Hold selected")
        )
    )
    target = {"frame_id": "world", "x": 1.0, "y": 2.0, "z": 11.0, "yaw": 0.0}
    workflow._wait_pose_at_target = lambda _tools, observed_target: (
        calls.append(("pose", observed_target))
        or ToolResult(True, {}, "pose stable in Hold")
    )

    workflow._stabilize_after_pylon_survey(tools, target)

    assert calls == [
        (
            "px4",
            "hold_direct",
            {
                "timeout_sec": workflow.args.px4_timeout_sec,
                "postcondition_timeout_sec": workflow.args.px4_timeout_sec,
                "target_system": workflow.args.px4_target_system,
                "target_component": workflow.args.px4_target_component,
            },
        ),
        ("pose", target),
    ]
    assert [step["name"] for step in workflow.steps[-2:]] == [
        "select_hold_after_pylon_survey",
        "verify_over_corridor_pose_in_hold",
    ]


def test_powerline_refresh_returns_to_visible_staging_pose_and_holds(tmp_path):
    """The way down from over the corridor: cable-aware to the corridor-side waypoint, then the
    short straight leg in (a straight line from over the corridor passes the top conductor and
    Core's straight-path guard refuses it; W7 n76-staging)."""
    workflow = _workflow(tmp_path)
    calls = []
    tools = SimpleNamespace(
        activate_custom_operation=lambda **kwargs: (
            calls.append(("activate", kwargs))
            or ToolResult(True, {}, "activated")
        ),
        px4=lambda command, **kwargs: (
            calls.append(("px4", command, kwargs))
            or ToolResult(True, {}, "Hold selected")
        ),
    )
    target = {"frame_id": "world", "x": 1.0, "y": 2.0, "z": 0.6, "yaw": 0.0}
    waypoint = {"frame_id": "world", "x": 4.9, "y": -4.3, "z": 1.7, "yaw": -0.45}
    workflow._ensure_custom_operation_mode_settable = lambda _tools, label: calls.append(("ready", label))
    workflow._required_geometry_target = lambda position_id, _tools: (
        calls.append(("geometry", position_id)) or waypoint
    )
    workflow._fly_to_target = lambda _tools, observed_target, **kwargs: calls.append(
        ("fly", observed_target, kwargs)
    )
    workflow._wait_pose_at_target = lambda _tools, observed_target: (
        calls.append(("pose", observed_target))
        or ToolResult(True, {}, "pose stable")
    )

    workflow._return_to_powerline_staging_after_pylon_survey(tools, target)

    assert calls[0] == ("ready", "powerline_refresh")
    assert calls[1][0] == "activate"
    assert calls[2] == ("geometry", "low_entry_side")
    assert calls[3] == (
        "fly",
        waypoint,
        {
            "operation_name": "cable_aware_fly_to_position",
            "start_step_name": "start_cable_aware_return_to_corridor_side_after_pylons",
            "wait_step_name": "wait_cable_aware_return_to_corridor_side_after_pylons",
            "pose_step_name": "wait_pose_at_corridor_side_after_pylons",
            "ignore_altitude": True,
        },
    )
    assert calls[4] == (
        "fly",
        target,
        {
            "operation_name": "fly_to_position",
            "start_step_name": "start_return_to_powerline_staging_after_pylons",
            "wait_step_name": "wait_return_to_powerline_staging_after_pylons",
            "pose_step_name": "wait_pose_at_powerline_staging_after_pylons",
            "ignore_altitude": True,
        },
    )
    assert calls[5][0:2] == ("px4", "hold_direct")
    assert calls[6] == ("pose", target)
    assert [step["name"] for step in workflow.steps[-3:]] == [
        "activate_custom_operation_for_powerline_refresh",
        "select_hold_at_powerline_staging_after_pylons",
        "verify_powerline_staging_pose_in_hold",
    ]


def test_pylon_return_waypoint_is_configurable(tmp_path):
    args = build_parser().parse_args(
        ["--artifact-dir", str(tmp_path), "--pylon-return-waypoint-id", "low_opposite_side"]
    )
    assert args.pylon_return_waypoint_id == "low_opposite_side"
    assert build_parser().parse_args(["--artifact-dir", str(tmp_path)]).pylon_return_waypoint_id == "low_entry_side"


def test_staging_ftp_passes_ignore_altitude_to_operation_goal(tmp_path):
    workflow = _workflow(tmp_path)
    calls = []
    tools = SimpleNamespace(
        start_operation=lambda operation_name, **kwargs: (
            calls.append((operation_name, kwargs))
            or ToolResult(True, {"goal_id": "staging-goal"}, "accepted")
        )
    )
    workflow._wait_fly_goal_resilient = lambda *_args, **_kwargs: ToolResult(True, {}, "complete")
    workflow._verify_or_skip_pose = lambda *_args, **_kwargs: None

    workflow._fly_to_target(
        tools,
        {"frame_id": "world", "x": 1.0, "y": 2.0, "z": 0.3, "yaw": 0.0},
        operation_name="fly_to_position",
        start_step_name="start_staging",
        wait_step_name="wait_staging",
        pose_step_name="pose_staging",
        ignore_altitude=True,
    )

    assert calls[0][0] == "fly_to_position"
    assert calls[0][1]["ignore_altitude"] is True


def test_staging_caftp_retry_passes_ignore_altitude_without_skipping_clearance(tmp_path):
    workflow = _workflow(tmp_path)
    calls = []
    tools = SimpleNamespace(
        validate_stored_powerline_overview_against_sim_geometry=lambda **kwargs: (
            calls.append(("overview_validation", kwargs))
            or ToolResult(True, {}, "valid")
        ),
        validate_cable_aware_target_clearance=lambda **_kwargs: ToolResult(True, {}, "clear"),
        start_operation=lambda operation_name, **kwargs: (
            calls.append((operation_name, kwargs))
            or ToolResult(True, {"goal_id": "staging-caftp-goal"}, "accepted")
        ),
    )
    workflow._wait_fly_goal_resilient = lambda *_args, **_kwargs: ToolResult(True, {}, "complete")

    succeeded = workflow._try_cable_aware_fly_to_target_with_retries(
        tools,
        {"frame_id": "world", "x": 1.0, "y": 2.0, "z": 0.3, "yaw": 0.0},
        start_step_name="start_staging_caftp",
        wait_step_name="wait_staging_caftp",
        ignore_altitude=True,
    )

    assert succeeded is True
    assert calls[0] == (
        "overview_validation",
        {
            "max_line_error_m": workflow.args.max_sim_powerline_overview_line_error_m,
            "timeout_sec": workflow.args.overview_query_timeout_sec,
        },
    )
    assert calls[1][0] == "cable_aware_fly_to_position"
    assert calls[1][1]["ignore_altitude"] is True
    assert calls[1][1]["validate_sim_powerline_overview"] is False
    assert workflow.args.max_sim_powerline_overview_line_error_m == 0.75


def test_cable_aware_mission_start_uses_workflow_validation_without_direct_fallback(
    tmp_path,
):
    workflow = _workflow(tmp_path)
    target = {"frame_id": "world", "x": 1.0, "y": 2.0, "z": 0.3, "yaw": 0.0}
    calls = []
    workflow._try_cable_aware_fly_to_target_with_retries = (
        lambda observed_tools, observed_target, **kwargs: (
            calls.append((observed_tools, observed_target, kwargs)) or True
        )
    )
    workflow._verify_or_skip_pose = lambda *_args, **_kwargs: None

    tools = SimpleNamespace()
    workflow._fly_to_target(
        tools,
        target,
        operation_name="cable_aware_fly_to_position",
        start_step_name="start_mission",
        wait_step_name="wait_mission",
        pose_step_name="pose_mission",
        ignore_altitude=True,
    )

    assert calls == [
        (
            tools,
            target,
            {
                "start_step_name": "start_mission",
                "wait_step_name": "wait_mission",
                "ignore_altitude": True,
            },
        )
    ]


def test_automation_bypass_disables_manual_input_requirement_even_if_input_was_recent(tmp_path):
    workflow = _workflow(tmp_path)
    calls = []

    def px4(command, **kwargs):
        calls.append((command, kwargs))
        if command == "get_param":
            return ToolResult(True, {"param_value": 0.0, "param_type": 6})
        return ToolResult(True, {"param_value": kwargs["param_value"]})

    workflow._configure_px4_automation_input(SimpleNamespace(px4=px4))

    assert [call[0] for call in calls] == ["get_param", "set_param"]
    assert calls[1][1]["param_name"] == "COM_RC_IN_MODE"
    assert calls[1][1]["param_value"] == 4
    assert workflow._manual_input_mode_restore == {
        "param_name": "COM_RC_IN_MODE",
        "param_value": 0,
        "param_type": 6,
    }


def test_mission_behavior_trees_never_enable_ignore_altitude():
    workspace = Path(__file__).resolve().parents[3]
    behavior_trees = workspace / "src" / "III-Drone-Mission" / "behavior_trees"

    enabled = []
    for path in behavior_trees.glob("*.xml"):
        if 'ignore_altitude="true"' in path.read_text(encoding="utf-8").lower():
            enabled.append(path.name)

    assert enabled == []


# W7 n48-tf 2026-12-11: a staging target on the 2.0 m clearance was refused by the cable-aware
# precheck, and the workflow fell back to a plain FlyToPosition that climbed through the conductor
# corridor. A refused or failed cable-aware flight now fails its step with the reason.
class _RefusingTools:
    def __init__(self):
        self.started = []

    def validate_stored_powerline_overview_against_sim_geometry(self, **_kwargs):
        return ToolResult(True, {"lines": 4}, "stored overview matches")

    def validate_cable_aware_target_clearance(self, **_kwargs):
        return ToolResult(False, {"distance_m": 1.995},
                          "cable-aware target violates stored powerline clearance: 1.995 m < 2.000 m")

    def start_operation(self, name, **kwargs):
        self.started.append(name)
        return ToolResult(True, {"goal_id": "g"}, "started")


@pytest.mark.parametrize("mission_mode", ["inspection_demo", "reach_cable"])
def test_a_refused_cable_aware_target_fails_the_step_and_never_flies_plain(tmp_path, mission_mode):
    workflow = _workflow(tmp_path)
    workflow.args.mission_mode = mission_mode
    tools = _RefusingTools()
    target = {"frame_id": "world", "x": -0.1, "y": -1.0, "z": 11.2, "yaw": -1.0}
    operation, start_step, wait_step = workflow._mission_start_fly_operation()

    with pytest.raises(RuntimeError) as failure:
        workflow._fly_to_target(
            tools, target, operation_name=operation, start_step_name=start_step,
            wait_step_name=wait_step, pose_step_name="pose", ignore_altitude=True)

    assert "refused by the target clearance precheck" in str(failure.value)
    assert "1.995 m < 2.000 m" in str(failure.value)
    assert tools.started == []  # neither the cable-aware flight nor a plain FlyToPosition


def test_the_failure_reason_carries_the_attempt_detail():
    reason = MissionDeployWorkflow._cable_aware_failure_reason
    assert "no fresh overview" in reason([{"validation_success": False,
                                           "validation_message": "no fresh overview"}])["message"]
    exhausted = reason([{"validation_success": True, "target_clearance_success": True,
                         "wait_message": "goal finished with status=6"}])
    assert exhausted["step_suffix"] == "cable_aware_retries_exhausted"
    assert "status=6" in exhausted["message"]


def test_the_workflow_has_no_plain_flight_fallback():
    import inspect
    from iii_drone_mcp import mission_deploy_workflow
    source = inspect.getsource(mission_deploy_workflow)
    assert "fallback_operation_name" not in source
    assert not hasattr(MissionDeployWorkflow, "_run_fly_to_target_fallback")


class _InCorridorTargetTools(_RefusingTools):
    """A sensing target inside the clearance on purpose; the straight path is validated."""

    def __init__(self, path_ok):
        super().__init__()
        self.path_ok = path_ok

    def _lookup_world_drone_pose(self, **_kwargs):
        return {"x": 0.0, "y": -3.0, "z": 1.0, "yaw": 0.0}

    def validate_direct_path_clearance(self, **_kwargs):
        if self.path_ok:
            return ToolResult(True, {}, "the straight path never comes nearer to a conductor than its ends")
        return ToolResult(False, {}, "a straight flight would pass 0.10 m from line 4, nearer than its ends (1.90 m)")


def test_an_in_corridor_target_flies_straight_only_on_a_validated_path(tmp_path):
    workflow = _workflow(tmp_path)
    workflow._wait_fly_goal_resilient = lambda *_args, **_kwargs: ToolResult(True, {}, "arrived")
    workflow._verify_or_skip_pose = lambda *_args, **_kwargs: None
    target = {"frame_id": "world", "x": 0.0, "y": -1.0, "z": 1.0, "yaw": 0.0}

    tools = _InCorridorTargetTools(path_ok=True)
    workflow._fly_to_target(tools, target, operation_name="cable_aware_fly_to_position",
                            start_step_name="start_staging", wait_step_name="wait_staging",
                            pose_step_name="pose", ignore_altitude=True)
    assert tools.started == ["fly_to_position"]

    tools = _InCorridorTargetTools(path_ok=False)
    with pytest.raises(RuntimeError) as failure:
        workflow._fly_to_target(tools, target, operation_name="cable_aware_fly_to_position",
                                start_step_name="start_staging", wait_step_name="wait_staging",
                                pose_step_name="pose", ignore_altitude=True)
    assert "refused by the target clearance precheck" in str(failure.value)
    assert "nearer than its ends" in str(failure.value)
    assert tools.started == []


# --- Fly leg waits: feedback staleness and the leg budget (N81, 2026-12-12) -------------------

class _Clock:
    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class _Deadline:
    def __init__(self, clock, seconds):
        self.clock, self.end = clock, clock.now + seconds if seconds > 0.0 else None

    def expired(self):
        return self.end is not None and self.clock.now >= self.end


class _DeadlineWithNow(_Deadline):
    def now(self):
        return self.clock.now


class _LegTools:
    """A fly goal whose feedback and result follow a script over a fake clock."""

    def __init__(self, clock, *, feedback_until=None, finish_at=None, result=None, accepted_at=None,
                 start=(-2.57, -11.75, 11.25), entity_state="active"):
        self.clock = clock
        self.started_at = clock.now
        self.feedback_until = feedback_until  # seconds after start; None: never feedback
        self.finish_at = finish_at
        self.result = result or {"state": "succeeded", "result": {"success": True, "error": ""}}
        self.accepted_at = clock.now if accepted_at is None else accepted_at
        self.start = {"x": start[0], "y": start[1], "z": start[2], "yaw": 0.0}
        self.entity_state = entity_state
        self.feedback_count = 0
        self.last_feedback_at = None
        self.spins = 0

    def operation_goal_status(self, goal_id):
        elapsed = self.clock.now - self.started_at
        if self.feedback_until is not None and elapsed <= self.feedback_until:
            self.feedback_count += 1
            self.last_feedback_at = self.clock.now
        if self.finish_at is not None and elapsed >= self.finish_at:
            data = {"goal_id": goal_id, "feedback_count": self.feedback_count, **self.result}
            return ToolResult(True, data, data["state"])
        data = {"goal_id": goal_id, "state": "active", "accepted_at": self.accepted_at,
                "feedback_count": self.feedback_count, "last_feedback_at": self.last_feedback_at}
        return ToolResult(True, data, "active")

    def _vehicle_deadline(self, seconds):
        return _Deadline(self.clock, seconds)

    def _lookup_world_drone_pose(self, **_kwargs):
        return dict(self.start)

    def configured_parameters(self, fallbacks, **_kwargs):
        return dict(fallbacks), {name: "configuration" for name in fallbacks}

    def _wait_operation_idle(self, **_kwargs):
        raise AssertionError("a fly leg's wait never probes the maneuver queue: only its result ends it")

    def spin_operation_goal(self, goal_id, timeout_sec=0.1):
        self.spins += 1
        self.clock.now += timeout_sec
        return self.operation_goal_status(goal_id)

    def cancel_operation_goal(self, goal_id, **_kwargs):
        raise AssertionError("a fly leg's wait never cancels its goal")

    def system(self, command, **_kwargs):
        text = f"maneuver_controller: {self.entity_state}\ncustom_operation: {self.entity_state}"
        return ToolResult(True, {"stdout": text}, "status")


PYLON_2 = {"frame_id": "world", "x": 5.91, "y": 22.07, "z": 11.12, "yaw": -1.73}


@pytest.fixture
def clock(monkeypatch):
    from iii_drone_mcp import mission_deploy_workflow
    fake = _Clock()
    monkeypatch.setattr(mission_deploy_workflow.time, "time", fake.time)
    monkeypatch.setattr(mission_deploy_workflow.time, "sleep", fake.sleep)
    return fake


def test_the_leg_budget_follows_cores_planned_duration():
    limits = dict(MissionDeployWorkflow.LEG_TIMING_FALLBACKS)
    start = {"x": -2.57, "y": -11.75, "z": 11.25}
    budget = MissionDeployWorkflow.fly_leg_budget(
        start, PYLON_2, limits, operation_name="fly_to_position", factor=3.0, allowance_sec=60.0,
        cable_aware_path_length_factor=2.0)
    # SIM 2026-12-12 int1: the 34.8 m pylon_2 leg; Core planned 142.7 s and the wait took 148 s.
    assert 140.0 < budget["planned_sec"] < 150.0
    assert budget["budget_sec"] == pytest.approx(3.0 * budget["planned_sec"] + 60.0)
    assert budget["budget_sec"] > 2.5 * 148.0
    cable_aware = MissionDeployWorkflow.fly_leg_budget(
        start, PYLON_2, limits, operation_name="cable_aware_fly_to_position", factor=3.0,
        allowance_sec=60.0, cable_aware_path_length_factor=2.0)
    assert cable_aware["planned_sec"] == pytest.approx(2.0 * budget["planned_sec"])


def test_a_climb_is_timed_by_the_climb_speed():
    limits = dict(MissionDeployWorkflow.LEG_TIMING_FALLBACKS)
    limits[MissionDeployWorkflow.INTERPOLATION + "max_up_velocity_m_s"] = 0.2
    budget = MissionDeployWorkflow.fly_leg_budget(
        {"x": 0.0, "y": 0.0, "z": 1.0}, {"x": 0.0, "y": 0.0, "z": 5.0}, limits,
        operation_name="fly_to_position", factor=3.0, allowance_sec=60.0, cable_aware_path_length_factor=2.0)
    assert budget["directional_speed_m_s"] == pytest.approx(0.2)
    assert budget["planned_sec"] == pytest.approx(1.875 * 4.0 / 0.2)


def test_a_long_healthy_leg_with_steady_feedback_succeeds(tmp_path, clock):
    workflow = _workflow(tmp_path)
    tools = _LegTools(clock, feedback_until=150.0, finish_at=150.0)
    result = workflow._wait_fly_goal_resilient(tools, "g", PYLON_2, operation_name="fly_to_position")
    assert result.success, result.message
    assert result.data["leg_budget"]["source"] == "derived"


def test_feedback_that_stops_mid_leg_fails_with_the_runtime_state(tmp_path, clock):
    # N76 int1 2026-12-12: the system was shut down 121 s into the pylon_2 leg.
    workflow = _workflow(tmp_path)
    tools = _LegTools(clock, feedback_until=121.0, entity_state="inactive")
    result = workflow._wait_fly_goal_resilient(tools, "g", PYLON_2, operation_name="fly_to_position")
    assert not result.success
    assert result.message.startswith("goal feedback stale: no feedback for 10.")
    assert "maneuver_controller inactive, custom_operation inactive" in result.message
    assert "m from the target" in result.message
    assert 131.0 <= clock.now - 1000.0 <= 132.0


def test_a_goal_that_never_gives_feedback_is_stale_after_the_limit(tmp_path, clock):
    workflow = _workflow(tmp_path)
    tools = _LegTools(clock, feedback_until=None)
    result = workflow._wait_fly_goal_resilient(tools, "g", PYLON_2, operation_name="fly_to_position")
    assert not result.success
    assert "none received since the goal was accepted" in result.message
    assert clock.now - 1000.0 < 11.0


def test_a_leg_whose_feedback_flows_but_never_ends_exceeds_its_budget(tmp_path, clock):
    workflow = _workflow(tmp_path)
    tools = _LegTools(clock, feedback_until=1.0e9)
    result = workflow._wait_fly_goal_resilient(tools, "g", PYLON_2, operation_name="fly_to_position")
    assert not result.success
    assert result.message.startswith("leg budget exceeded:")
    assert "3 x the" in result.message
    budget = result.data["leg_budget"]["budget_sec"]
    assert budget <= clock.now - 1000.0 <= budget + 1.0


def test_a_fixed_wait_timeout_overrides_the_derived_budget(tmp_path, clock):
    workflow = _workflow(tmp_path)
    workflow.args.fly_wait_timeout_sec = 30.0
    tools = _LegTools(clock, feedback_until=1.0e9)
    result = workflow._wait_fly_goal_resilient(tools, "g", PYLON_2, operation_name="fly_to_position")
    assert "--fly-wait-timeout-sec" in result.message
    assert 30.0 <= clock.now - 1000.0 <= 31.0


def test_a_refused_or_failed_goal_reports_its_cause(tmp_path, clock):
    # W7 n76-staging 2026-12-12: Core's guard refused the return leg; the step said only "failed".
    workflow = _workflow(tmp_path)
    reason = ("fly_to_position rejected: from [-0.15, -1.00, 11.49] to [-1.02, -1.43, 0.64] m: the straight "
              "path passes 0.36 m from stored conductor 4")
    tools = _LegTools(clock, feedback_until=0.0, finish_at=0.5,
                      result={"state": "failed", "result": {"success": False, "error": reason}})
    result = workflow._wait_fly_goal_resilient(tools, "g", PYLON_2, operation_name="fly_to_position")
    assert not result.success
    assert result.message == f"failed: {reason}"


def test_a_failed_goal_names_cores_reason_code(tmp_path, clock):
    # N92: the step's record carries Core's stable reason code next to the message.
    workflow = _workflow(tmp_path)
    reason = "fly_to_position rejected: the straight path passes 0.36 m from stored conductor 4"
    tools = _LegTools(clock, feedback_until=0.0, finish_at=0.5,
                      result={"state": "failed", "error_code": "STRAIGHT_PATH_CONDUCTOR_GUARD",
                              "result": {"success": False, "error": reason,
                                         "error_code": "STRAIGHT_PATH_CONDUCTOR_GUARD"}})
    result = workflow._wait_fly_goal_resilient(tools, "g", PYLON_2, operation_name="fly_to_position")
    assert not result.success
    assert result.message == f"failed [reason_code=STRAIGHT_PATH_CONDUCTOR_GUARD]: {reason}"


# --- Retries decide on Core's reason code, not its wording (N92) --------------------------------

@pytest.mark.parametrize("code", ["PLANNING_TIME_LIMIT", "PLANNER_NO_PATH", "PLANNER_FAILED",
                                  "TARGET_TOO_CLOSE_TO_CONDUCTOR", "NO_POWERLINE_OVERVIEW"])
def test_a_planner_or_target_failure_is_not_retried_whatever_its_wording(code):
    record = {"validation_success": True, "target_clearance_success": True,
              "wait_success": False, "wait_message": "failed: a reworded message",
              "wait_data": {"state": "failed", "error_code": code}}
    assert MissionDeployWorkflow._cable_aware_failure_should_stop_retrying(record)


@pytest.mark.parametrize("code", ["TRANSIT_FOLLOWING_ERROR", "REFERENCE_LOSS", "CONTINUITY_REJECT", "", None])
def test_other_failures_are_retried_even_when_their_text_names_the_planner(code):
    # The old text markers ("a* failed", "cableawaretrajectoryplanner") no longer decide.
    record = {"validation_success": True, "target_clearance_success": True,
              "wait_success": False, "wait_message": "failed: CableAwareTrajectoryPlanner: A* failed",
              "wait_data": {"state": "failed", "error_code": code}}
    assert not MissionDeployWorkflow._cable_aware_failure_should_stop_retrying(record)


def test_the_exhausted_reason_names_the_last_attempts_code():
    reason = MissionDeployWorkflow._cable_aware_failure_reason
    exhausted = reason([{"validation_success": True, "target_clearance_success": True,
                         "wait_message": "failed: the vehicle stopped following its reference",
                         "wait_data": {"error_code": "TRANSIT_FOLLOWING_ERROR"}}])
    assert exhausted["reason_code"] == "TRANSIT_FOLLOWING_ERROR"
    assert "[reason_code=TRANSIT_FOLLOWING_ERROR]" in exhausted["message"]


# --- A leg ends on the operation's result (N86, 2026-12-12) ------------------------------------

def test_a_leg_ends_on_its_result_the_pass_it_arrives_without_probing_or_cancelling(tmp_path, clock):
    # N86 int1 2026-12-12: the result reached the MCP 10-230 ms after the Custom Operation sent
    # it, but in 5 of 35 legs it arrived while the wait probed the maneuver queue; the wait then
    # queried the Gazebo pose for 4-5 s and cancelled a goal that had already succeeded.
    workflow = _workflow(tmp_path)
    tools = _LegTools(clock, feedback_until=30.0, finish_at=30.05)
    result = workflow._wait_fly_goal_resilient(tools, "g", PYLON_2, operation_name="fly_to_position")
    assert result.success, result.message
    assert result.message == "succeeded"
    assert "recovered_from" not in result.data
    # Seen on the first pass after it arrived: at most one poll period late.
    assert clock.now - 1000.0 <= 30.05 + MissionDeployWorkflow.RESULT_POLL_PERIOD_SEC + 1e-9


def test_an_arrived_vehicle_without_a_result_is_not_a_finished_leg(tmp_path, clock):
    # The Custom Operation's result is the only end of a leg: a goal that stops giving feedback
    # without a result fails on the staleness limit with the runtime state, it is never declared
    # done from the vehicle's pose.
    workflow = _workflow(tmp_path)
    tools = _LegTools(clock, feedback_until=20.0)
    result = workflow._wait_fly_goal_resilient(tools, "g", PYLON_2, operation_name="fly_to_position")
    assert not result.success
    assert result.message.startswith("goal feedback stale")


def test_spinning_for_a_goal_takes_its_result_when_it_arrives(monkeypatch):
    from iii_drone_mcp import agent_tools

    class _Future:
        def __init__(self):
            self.callbacks, self._done = [], False

        def add_done_callback(self, callback):
            self.callbacks.append(callback)

        def done(self):
            return self._done

        def complete(self):
            self._done = True
            for callback in self.callbacks:
                callback(self)

        def result(self):
            return SimpleNamespace(status=4, result=SimpleNamespace(success=True, error=""))

    future = _Future()
    goal_handle = SimpleNamespace(accepted=True, goal_id=None, get_result_async=lambda: future)
    send_future = SimpleNamespace(done=lambda: True, result=lambda: goal_handle)
    client = SimpleNamespace(wait_for_server=lambda **_k: True,
                             send_goal_async=lambda *_a, **_k: send_future)
    tools = agent_tools.DroneAgentTools.__new__(agent_tools.DroneAgentTools)
    tools._operation_goals = {}
    tools._mcp_session_id = "s"
    tools._max_goal_feedback_messages = 10
    tools.node = object()
    tools._active_operation_record = lambda: None
    tools._expire_stale_operation_records = lambda **_k: None
    tools._message_to_nested_dict = lambda message: {"success": getattr(message, "success", None)}
    monkeypatch.setattr(agent_tools.rclpy, "spin_once", lambda *_a, **_k: None)
    monkeypatch.setattr(agent_tools.rclpy, "spin_until_future_complete",
                        lambda _node, awaited, **_k: future.complete() if awaited is future else None)
    monkeypatch.setattr(agent_tools.rclpy, "ok", lambda: True)
    started = tools._start_operation_goal(
        action_name="fly_to_position", client=client, goal=object(), target_summary={},
        reference_frame="world", kwargs={"require_maneuver_controller_ready": False})
    assert started.success, started.message
    goal_id = started.data["goal_id"]
    assert started.data["state"] == "active" and started.data["completed_at"] is None
    status = tools.spin_operation_goal(goal_id, timeout_sec=0.1)
    assert status.message == "succeeded"
    assert status.data["completed_at"] is not None
