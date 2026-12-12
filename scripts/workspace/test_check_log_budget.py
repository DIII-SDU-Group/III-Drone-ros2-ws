"""Tests of the flight log budget (scripts/workspace/check_log_budget.py)."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_log_budget as budget  # noqa: E402


def _flight(tmp_path: Path, lines: dict[str, list[str]], minutes: float = 2.0) -> Path:
    flight = tmp_path / "2026-12-10_00-00-00Z"
    end = f"2026-12-10T00:{int(minutes):02d}:{int(round((minutes % 1) * 60)):02d}Z"
    (flight / "logs").mkdir(parents=True)
    (flight / "flight.yaml").write_text(f"started_at: '2026-12-10T00:00:00Z'\nended_at: '{end}'\n")
    for entity, content in lines.items():
        directory = flight / "logs" / entity
        directory.mkdir()
        (directory / "output.log").write_text("\n".join(content) + "\n")
    return flight


def test_lines_are_classified_and_templated():
    level, logger, message, seconds = budget.classify("[WARN] [1791790692.683498779] [rcl]: lost 12 frames")
    assert (level, logger, message) == ("WARN", "rcl", "lost 12 frames") and seconds > 0
    level, logger, message, _ = budget.classify(
        "2026-12-03T15:19:07.855394+00:00 iii bash[777]: <4>WARNING [iii.daemon] request start refused: x")
    assert (level, logger, message) == ("WARN", "iii.daemon", "request start refused: x")
    assert budget.template("pose 1.25 m after 3 s (pid 4411)") == "pose # m after # s (pid #)"
    # The PX4 link's journal (mavsdk_server): its warnings and errors count.
    level, logger, message, seconds = budget.classify(
        "2026-12-12T06:40:32.535491+00:00 iii-integration3 bash[397350]: [06:40:32|Error] User callback queue overflown")
    assert (level, logger, message) == ("ERROR", "mavsdk", "User callback queue overflown") and seconds > 0
    assert budget.classify("[06:40:32|Warn ] User callback queue slow (queue size: 10).")[0] == "WARN"
    assert budget.classify("[06:21:34|Debug] MAVLink: info: Disarmed by landing")[0] == "DEBUG"
    # PX4's acks of the commands III's ROS side sent: normal operation.
    assert budget.classify("[06:22:55|Warn ] Received ack for not-existing command: 176! Ignoring...")[0] == "INFO"


def test_a_spamming_template_fails_and_a_quiet_flight_passes(tmp_path):
    spam = [f"[WARN] [1791790692.{i:09d}] [maneuver_controller]: no gripper TF ({i})" for i in range(400)]
    flight = _flight(tmp_path, {"maneuver_controller": spam})
    report, failures = budget.check(flight, clean=False, max_per_min=60, min_count=20, max_warn_per_min=5)
    assert report["lines"] == 400 and report["minutes"] == 2.0
    assert len(failures) == 1 and "no gripper TF (#)" in failures[0]

    quiet = [f"[INFO] [1791790692.{i:09d}] [mission_executor]: step {i}" for i in range(10)]
    _, failures = budget.check(_flight(tmp_path / "q", {"mission_executor": quiet}), clean=True,
                               max_per_min=60, min_count=20, max_warn_per_min=5)
    assert failures == []


def test_a_clean_run_budgets_warnings(tmp_path):
    lines = [f"[WARN] [1791790692.{i:09d}] [x]: warning kind {chr(65 + i % 26)}" for i in range(12)]
    flight = _flight(tmp_path, {"x": lines}, minutes=1.0)
    _, failures = budget.check(flight, clean=True, max_per_min=60, min_count=20, max_warn_per_min=5)
    assert failures and "clean run" in failures[0]
    _, failures = budget.check(flight, clean=False, max_per_min=60, min_count=20, max_warn_per_min=5)
    assert failures == []


def test_a_clean_run_tolerates_a_single_warning_in_a_short_flight(tmp_path):
    # W7 final3 2026-12-11: one rosbag2 "messages lost" WARN in a 10 s flight
    # (6/min) failed the clean budget; the per-template rule already ignores
    # a short flight's few lines.
    one = ["[WARN] [1791790692.000000000] [rosbag2_recorder]: Number of messages lost on the transport layer: 1"]
    flight = _flight(tmp_path / "one", {"ros2_bag": one}, minutes=10.0 / 60.0)
    _, failures = budget.check(flight, clean=True, max_per_min=60, min_count=20, max_warn_per_min=5)
    assert failures == []
    three = [f"[WARN] [1791790692.{i:09d}] [x]: warning kind {chr(65 + i)}" for i in range(3)]
    flight = _flight(tmp_path / "three", {"x": three}, minutes=10.0 / 60.0)
    _, failures = budget.check(flight, clean=True, max_per_min=60, min_count=20, max_warn_per_min=5)
    assert failures and "clean run" in failures[0]
