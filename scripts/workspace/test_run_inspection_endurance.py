"""Offline tests for the inspection endurance acceptance evaluator."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_inspection_endurance as endurance  # noqa: E402

START = "2026-09-28T06:00:00+00:00"
DEADLINE = "2026-09-28T06:30:00+00:00"


@pytest.fixture(autouse=True)
def _no_real_px4_logs(monkeypatch) -> None:
    # evaluate() scans the workspace's real PX4 SITL logs; keep tests hermetic.
    monkeypatch.setattr(endurance, "PX4_SITL_LOG_ROOTS", ())
    # Every cycle's cable release is judged from those logs; by default each
    # release passed.
    monkeypatch.setattr(endurance.cable_release_ulog, "report",
                        lambda *args: {"available": True, "releases": [{"failures": []}] * 100, "failures": []})

def cycle(resumed: str, charging: str = "2026-09-28T06:05:00+00:00",
          leave: str = "2026-09-28T06:05:40+00:00") -> dict:
    return {"cable_charging_active_at": charging,
            "leave_cable_succeeded_activation_receipt_at": leave,
            "inspection_resumed_receipt_at": resumed}


def write_run(tmp_path: Path, *, cycles: list[dict], events: list[dict] | None = None,
              execution: dict | None = None, **observer_overrides) -> Path:
    observer = {"mission_outcome": "duration_elapsed", "mission_failures": [], "mode_failures": [],
                "mission_failure_latched": False, "cleanup_outcome": "safe_landed_disarmed",
                "mission_started_at": START, "duration_elapsed_at": DEADLINE,
                "active_duration_sec": 1800.0, "completed_cycles": cycles}
    observer.update(observer_overrides)
    default_events = [{"event": "charging_full_verified",
                       "evidence": {"battery_remaining": 0.99, "battery_age_sec": 0.01}}] * len(cycles)
    default_events += [{"event": "final_safe_landed_disarmed",
                        "cleanup_safety_evidence": {"safe_landed_disarmed": True}}]
    files = {"run_plan.json": {"target": "sim", "duration_sec": 1800, "required_cycles": 2},
             "execution_result.json": execution or {"driver_exit": 0, "observer_exit": 0, "probe_exit": 0},
             "mission_lifecycle_observation.json": observer,
             "driver_events.json": default_events if events is None else events}
    for name, content in files.items():
        (tmp_path / name).write_text(json.dumps(content))
    return tmp_path


def test_accepts_complete_in_window_run(tmp_path: Path) -> None:
    run_dir = write_run(tmp_path, cycles=[cycle("2026-09-28T06:10:00+00:00"),
                                          cycle("2026-09-28T06:20:00+00:00")])
    report = endurance.evaluate(run_dir)
    assert report["accepted"], report["failures"]
    assert report["completed_cycles_in_window"] == 2
    assert json.loads((run_dir / "acceptance_report.json").read_text())["accepted"] is True


def test_cycle_resumed_after_deadline_is_not_counted(tmp_path: Path) -> None:
    run_dir = write_run(tmp_path, cycles=[cycle("2026-09-28T06:10:00+00:00"),
                                          cycle("2026-09-28T06:30:00.500000+00:00")])
    report = endurance.evaluate(run_dir)
    assert not report["accepted"]
    assert report["completed_cycles_total"] == 2
    assert report["completed_cycles_in_window"] == 1


def test_reports_every_failure_without_short_circuit(tmp_path: Path) -> None:
    run_dir = write_run(tmp_path, cycles=[cycle("2026-09-28T06:10:00+00:00",
                                                leave="2026-09-28T06:08:00+00:00")],
                        execution={"driver_exit": 1, "observer_exit": 0, "probe_exit": 0},
                        events=[{"event": "leave_cable_commanded"}],
                        mission_failure_latched=True)
    failures = endurance.evaluate(run_dir)["failures"]
    assert "driver_exit=1" in failures
    assert "mission failure latched" in failures
    assert "manual recharge/leave intent used" in failures
    assert any("charging_to_leave" in failure for failure in failures)
    assert "driver did not prove final landed/disarmed" in failures


def test_live_checks_use_injected_status_and_fault_counts(tmp_path: Path) -> None:
    run_dir = write_run(tmp_path, cycles=[cycle("2026-09-28T06:10:00+00:00"),
                                          cycle("2026-09-28T06:20:00+00:00")])
    target = endurance.Target("sim", "container", None)
    unsafe = {"freshness": "fresh", "latest": {"command_transport": {"armed": True, "in_air": False},
                                               "ros_uxrce": {"armed": False, "in_air": False}}}
    plan = json.loads((run_dir / "run_plan.json").read_text())
    plan["started_at"] = "2026-09-28T06:00:00+00:00"
    (run_dir / "run_plan.json").write_text(json.dumps(plan))
    start = 1790575200  # 2026-09-28T06:00:00Z
    lines = [f"[ERROR] [{start + 60}.1] [control.maneuver_controller]: CableAware terminal tracking failed: continuity envelope 12",
             f"[WARN] [{start + 61}.2] [mission.executor]: slow response 3 ms",
             f"[ERROR] [{start - 60}.0] [control.maneuver_controller]: before the run, ignored"]
    report = endurance.evaluate(run_dir, target=target, fetch_status=lambda host: unsafe,
                                log_lines=lambda t, d: lines, strict_warnings=True)
    assert not report["accepted"]
    assert report["log_counts"] == {"ERROR": 1, "WARN": 1, "FATAL": 0}
    assert any("continuity faults" in failure for failure in report["failures"])
    assert any("1 ERROR" in failure for failure in report["failures"])
    assert any("1 WARN" in failure for failure in report["failures"])
    assert "final Runtime API status is not fresh landed/disarmed" in report["failures"]


def test_a_continuity_fault_is_counted_by_its_reason_code(tmp_path: Path) -> None:
    """The consumer's line carries reason_code=CONTINUITY_REJECT whatever its wording."""
    run_dir = write_run(tmp_path, cycles=[cycle("2026-09-28T06:10:00+00:00")])
    plan = json.loads((run_dir / "run_plan.json").read_text())
    plan["started_at"] = "2026-09-28T06:00:00+00:00"
    (run_dir / "run_plan.json").write_text(json.dumps(plan))
    start = 1790575200  # 2026-09-28T06:00:00Z
    lines = [f"[ERROR] [{start + 60}.1] [mission.custom_operation]: ManeuverReferenceClient::beginReferenceLossStop() "
             "[reason_code=CONTINUITY_REJECT]: a reworded continuity fault after 0.184 s"]
    report = endurance.evaluate(run_dir, target=endurance.Target("sim", "container", None),
                                fetch_status=lambda host: {"freshness": "fresh", "latest": {}},
                                log_lines=lambda t, d: lines, strict_warnings=False)
    assert report["continuity_faults"]["reason_code=CONTINUITY_REJECT"] == 1
    assert any("continuity faults" in failure for failure in report["failures"])


def test_hil_observer_commands_go_over_ssh_with_bounded_options() -> None:
    target = endurance.Target("hil", "container", "192.0.2.10")
    command = target.observer_shell("true")
    assert command[0] == "ssh" and "BatchMode=yes" in command and "ConnectTimeout=8" in command
    assert command[-2] == "iii@192.0.2.10"
    assert "setup_hil.bash" in command[-1]


def test_log_patterns_group_repeated_diagnostics() -> None:
    lines = [f"[ERROR] [100.0] [ctl]: Terminal hold stream fwp:{n}:1 failed (phase=2)" for n in range(5)]
    lines.append("[INFO] [100.0] [ctl]: ignored")
    summary = endurance.summarize_log_lines(lines, 0, 200)
    assert summary["counts"]["ERROR"] == 5
    assert len(summary["patterns"]) == 1 and summary["patterns"][0]["count"] == 5


def test_fresh_start_recreates_the_simulation_epoch_per_target() -> None:
    sim = [(command[1:], required) for command, required in endurance.fresh_start_commands("sim", None)]
    assert sim == [(["stack", "stop"], False),
                   (["stack", "start", "--headless", "--recreate-sim"], True)]
    hil = endurance.fresh_start_commands("hil", "192.0.2.10")
    assert [(command[1:], required) for command, required in hil] == [
        (["hil", "restart", "--headless", "--host", "192.0.2.10"], True)]


def test_identical_lines_from_duplicate_log_files_count_once() -> None:
    line = "[ERROR] [150.123456789] [ctl]: stream failed"
    summary = endurance.summarize_log_lines([line, line, line + "  "], 0, 200)
    assert summary["counts"]["ERROR"] == 1


def test_recorder_transport_loss_is_a_metric_not_a_quirk() -> None:
    lines = ["[WARN] [150.1] [rosbag2_recorder]: Number of messages lost on the transport layer: 20",
             "[WARN] [150.2] [other_node]: Number of messages lost on the transport layer: 3"]
    summary = endurance.summarize_log_lines(lines, 0, 200)
    assert summary["recording_lost_messages"] == 20
    # Only the recorder's statistic is exempt; the same text elsewhere counts.
    assert summary["counts"]["WARN"] == 1


def test_recorder_info_loss_total_is_the_metric_and_info_lines_are_no_findings() -> None:
    # flight_recorder (N70): per-topic lines, then the total at INFO when no
    # reliable topic has a gap; at WARN (with a WARN per gap topic) when one has.
    lines = ["[INFO] [150.1] [rosbag2_recorder]: Messages lost on the transport layer on '/clock' "
             "(reliable, at a publisher match): 1; published before the subscription matched",
             "[INFO] [150.2] [rosbag2_recorder]: Number of messages lost on the transport layer: 0 "
             "(reliable topics 0, best-effort topics 0; not counted: 1 published before a publisher match)",
             "[INFO] [150.3] [mission_executor]: Mode started",
             "[WARN] [160.1] [rosbag2_recorder]: Messages lost on the transport layer on '/tf' (reliable): 3 "
             "while recording; the publisher dropped them from its history before the recorder took them",
             "[WARN] [160.2] [rosbag2_recorder]: Number of messages lost on the transport layer: 3 "
             "(reliable topics 3, best-effort topics 0; not counted: 0 published before a publisher match)"]
    summary = endurance.summarize_log_lines(lines, 0, 200)
    assert summary["recording_lost_messages"] == 3
    assert summary["counts"] == {"ERROR": 0, "WARN": 1, "FATAL": 0}


def test_final_vehicle_status_is_captured_once_and_reused(tmp_path: Path) -> None:
    run_dir = write_run(tmp_path, cycles=[cycle("2026-09-28T06:10:00+00:00"),
                                          cycle("2026-09-28T06:20:00+00:00")])
    plan = json.loads((run_dir / "run_plan.json").read_text())
    plan["started_at"] = START
    (run_dir / "run_plan.json").write_text(json.dumps(plan))
    target = endurance.Target("sim", "container", None)
    safe = {"freshness": "fresh", "latest": {"command_transport": {"armed": False, "in_air": False},
                                             "ros_uxrce": {"armed": False, "in_air": False}}}
    calls = []
    fetch = lambda host: calls.append(host) or safe  # noqa: E731
    assert endurance.evaluate(run_dir, target=target, fetch_status=fetch, log_lines=lambda t, d: [])["accepted"]
    def unavailable(host):
        raise OSError("stack stopped")
    report = endurance.evaluate(run_dir, target=target, fetch_status=unavailable, log_lines=lambda t, d: [])
    assert report["accepted"] and report["final_vehicle_safe"] is True
    assert calls == ["127.0.0.1"]


def _hold_run(tmp_path: Path, events: list[dict]) -> Path:
    files = {"run_plan.json": {"target": "sim", "scenario": "hold", "hold_phase": "reach_cable",
                               "duration_sec": 1800, "required_cycles": 4, "started_at": START},
             "execution_result.json": {"driver_exit": 0, "observer_exit": 0, "probe_exit": 0,
                                       "finished_at": DEADLINE},
             "driver_events.json": events}
    for name, content in files.items():
        (tmp_path / name).write_text(json.dumps(content))
    return tmp_path


SAFE_STATUS = {"freshness": "fresh", "latest": {"command_transport": {"armed": False, "in_air": False},
                                                "ros_uxrce": {"armed": False, "in_air": False}}}
HANDOVER_EVENTS = [{"event": "operator_hold_handover_verified", "phase": "reach_cable", "settled_sec": 0.4},
                   {"event": "final_safe_landed_disarmed",
                    "cleanup_safety_evidence": {"safe_landed_disarmed": True}}]


def test_hold_scenario_accepts_a_silent_verified_handover(tmp_path: Path) -> None:
    run_dir = _hold_run(tmp_path, HANDOVER_EVENTS)
    report = endurance.evaluate(run_dir, target=endurance.Target("sim", "c", None),
                                fetch_status=lambda host: SAFE_STATUS,
                                log_lines=lambda t, d: [
                                    "[WARN] [1790575300.0] [rosbag2_recorder]: "
                                    "Number of messages lost on the transport layer: 4"])
    assert report["accepted"], report["failures"]
    assert report["handover"]["settled_sec"] == 0.4
    assert report["recording_lost_messages"] == 4


def test_hold_scenario_rejects_any_warning_and_missing_handover(tmp_path: Path) -> None:
    run_dir = _hold_run(tmp_path, HANDOVER_EVENTS[1:])
    report = endurance.evaluate(run_dir, target=endurance.Target("sim", "c", None),
                                fetch_status=lambda host: SAFE_STATUS,
                                log_lines=lambda t, d: [
                                    "[WARN] [1790575300.0] [control.mc]: fly_to_position: Maneuver failed"])
    assert not report["accepted"]
    assert "operator Hold handover was not verified" in report["failures"]
    assert any("node logs not silent" in failure for failure in report["failures"])


def _hil_run(tmp_path: Path, disarm: dict | None) -> Path:
    run_dir = write_run(tmp_path, cycles=[cycle("2026-09-28T06:10:00+00:00"),
                                          cycle("2026-09-28T06:20:00+00:00")],
                        execution={"driver_exit": 0, "observer_exit": 0, "probe_exit": 0,
                                   "px4_monitor_exit": 0 if disarm and disarm["remained_disarmed"] else 1})
    (run_dir / "run_plan.json").write_text(json.dumps(
        {"target": "hil", "duration_sec": 1800, "required_cycles": 2, "physical_px4_monitor": True}))
    if disarm is not None:
        (run_dir / "physical_px4_disarm.json").write_text(json.dumps(disarm))
    return run_dir


def test_hil_acceptance_requires_the_physical_px4_disarm_record(tmp_path: Path) -> None:
    good = {"remained_disarmed": True, "failures": [], "observed_sec": 1900.0, "samples": 1890,
            "armed_samples": 0, "max_gap_sec": 1.2, "peers": ["10.41.10.2"]}
    (tmp_path / "good").mkdir()
    report = endurance.evaluate(_hil_run(tmp_path / "good", good))
    assert report["accepted"], report["failures"]
    assert report["physical_px4"]["armed_samples"] == 0

    (tmp_path / "missing").mkdir()
    report = endurance.evaluate(_hil_run(tmp_path / "missing", None))
    assert "missing physical_px4_disarm.json" in report["failures"]

    armed = dict(good, remained_disarmed=False, armed_samples=3,
                 failures=["physical PX4 reported armed in 3 samples"])
    (tmp_path / "armed").mkdir()
    report = endurance.evaluate(_hil_run(tmp_path / "armed", armed))
    assert "physical PX4: physical PX4 reported armed in 3 samples" in report["failures"]
    assert "px4_monitor_exit=1" in report["failures"]


def test_sim_acceptance_needs_no_physical_px4_record(tmp_path: Path) -> None:
    run_dir = write_run(tmp_path, cycles=[cycle("2026-09-28T06:10:00+00:00"),
                                          cycle("2026-09-28T06:20:00+00:00")])
    report = endurance.evaluate(run_dir)
    assert report["accepted"] and "physical_px4" not in report


def test_fast_cycles_accept_commanded_transitions_and_are_labelled(tmp_path: Path) -> None:
    events = [{"event": "inspection_recharge_commanded"}, {"event": "leave_cable_commanded"},
              {"event": "charging_full_verified", "evidence": {"battery_remaining": 0.99, "battery_age_sec": 0.01}},
              {"event": "charging_full_verified", "evidence": {"battery_remaining": 0.99, "battery_age_sec": 0.01}},
              {"event": "final_safe_landed_disarmed", "cleanup_safety_evidence": {"safe_landed_disarmed": True}}]
    run_dir = write_run(tmp_path, cycles=[cycle("2026-09-28T06:10:00+00:00"),
                                          cycle("2026-09-28T06:20:00+00:00")], events=events)
    assert "manual recharge/leave intent used" in endurance.evaluate(run_dir)["failures"]
    plan = json.loads((run_dir / "run_plan.json").read_text())
    (run_dir / "run_plan.json").write_text(json.dumps({**plan, "fast_cycles": True}))
    report = endurance.evaluate(run_dir)
    assert report["accepted"], report["failures"]
    assert report["fast_cycles"] is True


def test_sitl_imu_timing_counts_gaps_after_startup(tmp_path: Path, monkeypatch) -> None:
    import types
    import numpy as np

    root = tmp_path / "log"
    (root / "2026-09-29").mkdir(parents=True)
    log = root / "2026-09-29" / "12_00_00.ulg"
    log.write_bytes(b"x")
    stamps = np.arange(0, 5_000_000, 4000, dtype=np.int64)
    dt = np.full(len(stamps), 4000, dtype=np.int64)
    dt[0] = 2_400_000          # start-up gap, ignored
    dt[500] = 40_000           # real gap at 2 s
    dt[900] = 24_000
    fake = types.SimpleNamespace(data_list=[types.SimpleNamespace(
        name="sensor_combined", data={"timestamp": stamps, "accelerometer_integral_dt": dt})])
    monkeypatch.setitem(sys.modules, "pyulog", types.SimpleNamespace(ULog=lambda *a, **k: fake))
    monkeypatch.setattr(endurance, "ROOT", tmp_path)
    timing = endurance.sitl_imu_timing(0.0, 4e9, roots=(root,))
    assert timing["gaps"] == 2 and timing["worst_gap_ms"] == 40.0


def test_probe_window_stays_within_the_probe_bound() -> None:
    probe_source = (Path(__file__).resolve().parent / "hil_perception_probe.py").read_text()
    assert f"MAX_DURATION_SEC = {endurance.PROBE_MAX_DURATION_SEC:.1f}" in probe_source
    assert endurance.probe_duration_sec(1800) == 2400
    # Indefinite soak runs must not hand the probe a window it rejects.
    assert endurance.probe_duration_sec(604800) == endurance.PROBE_MAX_DURATION_SEC


def test_cable_release_failures_and_missing_releases_fail_acceptance(tmp_path: Path, monkeypatch) -> None:
    run_dir = write_run(tmp_path, cycles=[cycle("2026-09-28T06:10:00+00:00")])
    plan = json.loads((run_dir / "run_plan.json").read_text())
    plan["started_at"] = START
    (run_dir / "run_plan.json").write_text(json.dumps(plan))
    target = endurance.Target("sim", "container", None)
    safe = {"freshness": "fresh", "latest": {"command_transport": {"armed": False, "in_air": False},
                                             "ros_uxrce": {"armed": False, "in_air": False}}}

    monkeypatch.setattr(endurance.cable_release_ulog, "report", lambda *args: {
        "available": True, "releases": [{"failures": ["x"]}],
        "failures": ["cable release a.ulg: push saturates thrust (1.00)"]})
    report = endurance.evaluate(run_dir, target=target, fetch_status=lambda host: safe, log_lines=lambda t, d: [])
    assert not report["accepted"]
    assert "cable release a.ulg: push saturates thrust (1.00)" in report["failures"]
    assert json.loads((run_dir / "cable_release_report.json").read_text())["releases"]

    monkeypatch.setattr(endurance.cable_release_ulog, "report",
                        lambda *args: {"available": True, "releases": [], "failures": []})
    report = endurance.evaluate(run_dir, target=target, fetch_status=lambda host: safe, log_lines=lambda t, d: [])
    assert "cable releases in PX4 logs 0 < cycles 1" in report["failures"]



def test_physical_px4_monitor_follows_the_flight_controller_link() -> None:
    assert endurance.physical_px4_monitor_required(True, False) is True
    # A powered, reachable flight controller is monitored even when skipping is allowed.
    assert endurance.physical_px4_monitor_required(True, True) is True
    assert endurance.physical_px4_monitor_required(False, True) is False
    with pytest.raises(endurance.RunnerError, match="--without-physical-px4"):
        endurance.physical_px4_monitor_required(False, False)


def test_missing_bag_message_definitions_are_a_recording_note() -> None:
    lines = [
        "[WARN] [150.1] [rosbag2_cpp]: Message definition for topic '/c/hover/_action/status' with type "
        "'action_msgs/msg/GoalStatusArray' not found. Message definition will be left empty in bag.",
        "[WARN] [150.2] [other_node]: Message definition for topic '/x' with type 'a/msg/B' not found. "
        "Message definition will be left empty in bag.",
    ]
    summary = endurance.summarize_log_lines(lines, 100, 200)
    assert summary["recording_missing_definitions"] == ["/c/hover/_action/status"]
    assert summary["counts"]["WARN"] == 1


def test_exhausted_landing_cycles_are_reported(tmp_path: Path) -> None:
    run_dir = write_run(tmp_path, cycles=[cycle("2026-09-28T06:10:00+00:00"),
                                          cycle("2026-09-28T06:20:00+00:00")],
                        landing_exhausted_cycle_count=1)
    report = endurance.evaluate(run_dir)
    assert report["accepted"], report["failures"]
    assert report["landing_exhausted_cycles"] == 1


def test_flight_log_scan_reads_the_run_flights_node_and_journal_logs(tmp_path: Path) -> None:
    import os
    import subprocess

    marker = tmp_path / ".run_started"
    marker.write_text("")
    os.utime(marker, (1000, 1000))
    flight = tmp_path / "flight-data" / "sim" / "2026-12-02" / "2026-12-02_14-02-10Z"
    files = {
        flight / "logs" / "mission_executor" / "output.log":
            "[INFO] [1790575300.1] [mission_executor]: up\n[WARN] [1790575301.2] [mission_executor]: slow\n",
        flight / "logs" / "journal" / "runtime_api.log":
            "2026-12-02T14:02:11+00:00 iii iii-runtime-api[7]: [ERROR] [1790575302.3] [runtime_api]: broken\n",
        # Older than the run, the ground computer's GUI log, and PX4 files are not scanned.
        tmp_path / "flight-data" / "sim" / "2026-12-01" / "2026-12-01_10-00-00Z" / "logs" / "tf" / "output.log":
            "[ERROR] [1790000000.0] [tf]: old\n",
        tmp_path / "flight-data" / "sim" / "logs" / "ground" / "latest.log": "[ERROR] [1790575303.0] [gui]: x\n",
        flight / "px4" / "notes.log": "[ERROR] [1790575304.0] [px4]: x\n",
    }
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        os.utime(path, (2000, 2000))
    os.utime(next(p for p in files if "2026-12-01" in str(p)), (500, 500))

    script = endurance.flight_log_scan_command(str(tmp_path), "sim", str(marker))
    lines = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True).stdout.splitlines()

    assert sorted(lines) == ["[ERROR] [1790575302.3] [runtime_api]: broken",
                             "[WARN] [1790575301.2] [mission_executor]: slow"]
    summary = endurance.summarize_log_lines(lines, 1790575300, 1790575400)
    assert summary["counts"] == {"ERROR": 1, "WARN": 1, "FATAL": 0}
