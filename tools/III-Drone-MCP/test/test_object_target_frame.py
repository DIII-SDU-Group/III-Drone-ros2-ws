"""An object target (operation.fly_to_object, operation.hover_by_object) is in
the drone frame unless the caller names another frame (2026-12-11: the former
"world" default made Core compose the target with the drone's moving pose)."""

import pytest

from iii_drone_mcp.agent_tools import DroneAgentTools


def _tools() -> DroneAgentTools:
    # _target_from_dict needs no ROS node.
    return DroneAgentTools.__new__(DroneAgentTools)


def test_an_object_target_defaults_to_the_drone_frame_and_a_cable():
    target = _tools()._target_from_dict({"target_id": 3, "target_transform": {"translation": {"z": 1.5}}})
    assert target.reference_frame_id == "drone"
    assert target.target_type == target.TARGET_TYPE_CABLE
    assert target.target_id == 3
    assert target.target_transform.translation.z == 1.5
    assert target.target_transform.rotation.w == 1.0


def test_an_empty_frame_is_the_drone_frame_and_the_world_frame_is_refused():
    tools = _tools()
    assert tools._target_from_dict({"target_id": 1, "reference_frame_id": ""}).reference_frame_id == "drone"
    assert tools._target_from_dict({"target_id": 1, "reference_frame_id": "cable_gripper"}).reference_frame_id == "cable_gripper"
    with pytest.raises(ValueError, match="'world' is refused"):
        tools._target_from_dict({"target_id": 1, "reference_frame_id": "world"})


def test_the_custom_operation_arguments_carry_the_drone_frame_and_the_stand_off():
    from iii_drone_mission.operations_client import OperationsClient

    arguments = OperationsClient._target_arguments({"target_id": 3, "target_transform": {"translation": {"z": 1.5}}})
    assert arguments["reference_frame_id"] == "drone"
    assert arguments["target_transform_translation_z"] == 1.5
    assert arguments["target_transform_rotation_w"] == 1.0
    target = _tools()._target_from_dict({"target_id": 3, "target_transform": {"translation": {"z": 1.5}}})
    from_message = OperationsClient._target_arguments(target)
    assert from_message["reference_frame_id"] == "drone"
    assert from_message["target_transform_translation_z"] == 1.5
