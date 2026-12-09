"""The MCP's system tool carries the daemon's lifecycle operation as data (items 8 and 9)."""

from iii_drone_mcp import lifecycle_operation


def _operation(state, steps, **extra):
    return {"id": "op", "title": "Boot", "state": state, "elapsed_s": 21.0, "steps": steps, "warnings": [], **extra}


def test_a_boot_with_an_agent_still_coming_up_is_no_failure():
    operation = _operation("succeeded", [
        {"phase": "Boot", "label": "Configuration server", "state": "done", "detail": "ready", "elapsed_s": 3.1},
        {"phase": "Boot", "label": "DDS agent (micro_ros_agent)", "state": "waiting",
         "detail": "waiting for topic(s): /fmu/out/vehicle_status (20 s of 60 s)", "elapsed_s": 20.0},
    ], warnings=["Still coming up after the boot: DDS agent (micro_ros_agent). iii system start waits for them."])
    seen = []

    def fetch(url, timeout):
        seen.append((url, timeout))
        return {"operation": operation}

    data = lifecycle_operation.latest(url="http://pi:8765/", fetch=fetch)
    assert seen == [("http://pi:8765/cli/system/lifecycle", 3.0)]
    summary = data["lifecycle_operation"]
    assert summary["state"] == "succeeded" and summary["failed_steps"] == []
    assert summary["waiting_steps"][0]["label"] == "DDS agent (micro_ros_agent)"
    assert summary["step_count"] == 2 and summary["warnings"]


def test_a_failed_step_is_reported_and_an_unreachable_api_is_only_noted():
    operation = _operation("failed", [
        {"phase": "Start", "label": "cable_camera", "state": "failed", "detail": "its process exited (return code -11)"},
    ], error="System start failed")
    summary = lifecycle_operation.summary(operation)
    assert summary["error"] == "System start failed"
    assert summary["failed_steps"] == [{"phase": "Start", "label": "cable_camera",
                                        "detail": "its process exited (return code -11)", "elapsed_s": None}]

    def down(url, timeout):
        raise OSError("connection refused")

    assert lifecycle_operation.latest(url="http://x", fetch=down) == {"lifecycle_operation_error": "connection refused"}
    assert lifecycle_operation.latest(url="http://x", fetch=lambda u, t: {"operation": None}) == {"lifecycle_operation": None}
