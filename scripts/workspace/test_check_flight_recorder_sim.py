"""Offline tests for the flight recorder SIM check's helpers (no ROS needed)."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_flight_recorder_sim as check  # noqa: E402

EVENTS = [
    {"event": "flight_opened", "reason": "iii_boot", "previous": None},
    {"event": "armed"},
    {"event": "takeoff"},
    {"event": "mission_started", "mission_id": "sim-hover"},
    {"event": "node_started", "node": "x"},
    {"event": "mission_ended", "mission_id": "sim-hover"},
    {"event": "landed"},
    {"event": "disarmed"},
    {"event": "flight_closed", "reason": "cut"},
]


def test_missing_in_order_matches_names_fields_and_order() -> None:
    expected = ["armed", "takeoff", ("mission_started", {"mission_id": "sim-hover"}), "mission_ended",
                "landed", "disarmed", "flight_closed"]
    assert check.missing_in_order(EVENTS, expected) == []
    assert check.missing_in_order(EVENTS, [("mission_started", {"mission_id": "other"})]) == [
        "mission_started {'mission_id': 'other'}"]
    # Out of order: landed comes after takeoff, so takeoff after landed is missing.
    assert check.missing_in_order(EVENTS, ["landed", "takeoff"]) == ["takeoff"]
    assert check.missing_in_order([], ["armed"]) == ["armed"]


def test_closed_record_problems() -> None:
    good = {"ended_at": "2026-12-02T14:12:40Z", "end_reason": "cut", "flown": True, "takeoffs": 1,
            "missions": ["sim-hover"]}
    assert check.closed_record_problems(good, flown=True, takeoffs=1, mission_id="sim-hover") == []
    assert check.closed_record_problems({}, flown=True) == ["no flight.yaml"]
    problems = check.closed_record_problems({"end_reason": "shutdown", "flown": True, "takeoffs": 2},
                                            flown=False, takeoffs=0, mission_id="sim-hover")
    assert problems == ["no ended_at", "end_reason 'shutdown', not cut", "flown True, expected False",
                        "takeoffs 2, expected 0", "missions None lack sim-hover"]


def test_opened_at_cut_problems() -> None:
    record = {"start_reason": "cut", "previous": "A"}
    events = [{"event": "flight_opened", "reason": "cut", "previous": "A"}]
    assert check.opened_at_cut_problems(record, events, "A") == []
    assert check.opened_at_cut_problems({"start_reason": "iii_boot", "previous": None}, [], "A") == [
        "start_reason 'iii_boot', not cut", "previous None, not A",
        "its timeline has no flight_opened (cut) naming the previous flight"]


def test_pulled_px4_logs_need_a_complete_file(tmp_path: Path) -> None:
    (tmp_path / "px4").mkdir()
    (tmp_path / "px4" / "a.ulg").write_bytes(b"x" * 10)
    (tmp_path / "px4" / "b.ulg").write_bytes(b"x" * 5)
    record = {"px4_logs": [{"file": "a.ulg", "size": 10, "state": "pulled"},
                           {"file": "b.ulg", "size": 10, "state": "pulled"},  # short
                           {"file": "c.ulg", "size": 10, "state": "on_px4"},
                           {"file": "d.ulg", "state": "pulled"}]}  # absent
    assert check.pulled_px4_logs(record, tmp_path) == ["a.ulg"]
    assert check.pulled_px4_logs({}, tmp_path) == []
    assert check.on_px4_logs(record) == ["c.ulg"]


def test_result_line_is_the_closing_result() -> None:
    output = "Report:\n  x\n    rosbag OK\n\nResult: OK — iii flight-data pull\n"
    assert check.result_line(output) == "Result: OK — iii flight-data pull"
    assert check.result_line("nothing") == ""


def test_node_logs_and_running_entities(tmp_path: Path) -> None:
    (tmp_path / "logs" / "mission_executor").mkdir(parents=True)
    (tmp_path / "logs" / "mission_executor" / "output.log").write_text("up\n")
    assert check.missing_output_logs(tmp_path, ["mission_executor", "tf"]) == ["tf"]
    assert check.entity_directory_name("a/b c") == "a_b_c"
    assert check.running_entities({"managed_nodes": {"tf": "active", "pl_mapper": "inactive"}}) == ["tf"]
    assert check.running_entities({"processes": {"tf": {"alive": True}, "x": {"alive": False}}}) == ["tf"]
    assert check.running_entities({}) == []


def test_flight_directory_accepts_the_root_or_a_profile_root(tmp_path: Path) -> None:
    flight = "2026-12-02_14-02-10Z"
    assert check.flight_directory(tmp_path, "sim", flight) == tmp_path / "sim" / "2026-12-02" / flight
    (tmp_path / "2026-12-02" / flight).mkdir(parents=True)
    assert check.flight_directory(tmp_path, "sim", flight) == tmp_path / "2026-12-02" / flight


def test_report_collects_failures(capsys) -> None:
    report = check.Report()
    assert report.check("(a) x", True, "fine") is True
    report.check("(b) y", False, "broken")
    report.skip("(f) z", "not in SIM")
    assert report.failed == ["(b) y"]
    assert capsys.readouterr().out.splitlines() == ["PASS (a) x: fine", "FAIL (b) y: broken", "SKIP (f) z: not in SIM"]


def test_iii_passes_no_operation_controls_to_read_only_pulls(monkeypatch):
    seen = []

    def run(argv, **kwargs):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, "Result: OK", "")

    monkeypatch.setattr(check.subprocess, "run", run)
    check.iii("flight-data", "pull", "--latest")
    assert seen[0][1:] == ["flight-data", "pull", "--latest", "--non-interactive"]
    assert "--confirm" not in seen[0]
