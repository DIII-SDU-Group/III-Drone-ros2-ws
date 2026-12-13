"""A failed Custom Operation goal's stable reason code reaches the MCP goal record (N92)."""

from types import SimpleNamespace

from action_msgs.msg import GoalStatus

from iii_drone_mcp.agent_tools import DroneAgentTools, OperationGoalRecord


class _DoneFuture:
    def __init__(self, wrapped):
        self._wrapped = wrapped

    def done(self):
        return True

    def result(self):
        return self._wrapped


def _record(wrapped) -> OperationGoalRecord:
    return OperationGoalRecord(
        goal_id="g", mcp_session_id="s", action_name="cable_aware_fly_to_position", state="active",
        started_at=1.0, accepted_at=1.0, completed_at=None, cancel_requested_at=None, cancelled_at=None,
        failed_at=None, target_summary={}, reference_frame="world", client=None, goal_handle=None,
        result_future=_DoneFuture(wrapped))


def _tools() -> DroneAgentTools:
    tools = object.__new__(DroneAgentTools)
    tools.node = None
    return tools


def _poll(tools, record, monkeypatch):
    monkeypatch.setattr("iii_drone_mcp.agent_tools.rclpy.spin_once", lambda *_args, **_kwargs: None)
    tools._poll_operation_goal(record)
    return tools._operation_goal_snapshot(record)


def test_a_refused_goal_carries_cores_code_and_message(monkeypatch):
    result = SimpleNamespace(
        success=False, operation="cable_aware_fly_to_position", result_json="{}",
        error="cable_aware_fly_to_position rejected: the target is 1.8000 m from conductor 4",
        error_code="TARGET_TOO_CLOSE_TO_CONDUCTOR", goal_refused=True)
    record = _record(SimpleNamespace(status=GoalStatus.STATUS_ABORTED, result=result))
    snapshot = _poll(_tools(), record, monkeypatch)
    assert snapshot["state"] == "failed"
    assert snapshot["error_code"] == "TARGET_TOO_CLOSE_TO_CONDUCTOR"
    assert snapshot["goal_refused"] is True
    assert snapshot["error"].endswith("the target is 1.8000 m from conductor 4")


def test_a_result_from_a_head_without_codes_has_no_code(monkeypatch):
    result = SimpleNamespace(success=False, operation="fly_to_position", result_json="{}", error="failed")
    record = _record(SimpleNamespace(status=GoalStatus.STATUS_ABORTED, result=result))
    snapshot = _poll(_tools(), record, monkeypatch)
    assert snapshot["error_code"] is None
    assert snapshot["goal_refused"] is False


def test_a_cancelled_goal_is_cancelled(monkeypatch):
    result = SimpleNamespace(success=False, operation="hover", result_json="{}", error="operation cancelled",
                             error_code="CANCELLED", goal_refused=False)
    record = _record(SimpleNamespace(status=GoalStatus.STATUS_CANCELED, result=result))
    snapshot = _poll(_tools(), record, monkeypatch)
    assert snapshot["state"] == "cancelled"
    assert snapshot["error_code"] == "CANCELLED"
