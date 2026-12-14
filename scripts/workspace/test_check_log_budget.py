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


# -- a PX4 SITL start (SIM flights only) ---------------------------------------------

def _link_line(second: int, text: str, level: str = "Warn ") -> str:
    return (f"2026-12-10T00:00:{second:02d}.100000+00:00 iii-integration3 bash[2909820]: "
            f"[00:00:{second:02d}|{level}] {text}")


def _sitl_flight(tmp_path: Path, profile: str, journal: list[str], reason: str = "cut") -> Path:
    flight = _flight(tmp_path, {}, minutes=8.0)
    (flight / "flight.yaml").write_text(
        f"profile: {profile}\nstarted_at: '2026-12-10T00:00:00Z'\nended_at: '2026-12-10T00:08:00Z'\n")
    (flight / "timeline.jsonl").write_text(
        f'{{"t": "2026-12-10T00:00:00.000Z", "event": "flight_opened", "reason": "{reason}"}}\n')
    (flight / "logs" / "journal").mkdir()
    (flight / "logs" / "journal" / "px4_link.log").write_text("\n".join(journal) + "\n")
    return flight


def _sitl_start_journal() -> list[str]:
    burst = [_link_line(12 + i % 5, f"User callback queue slow (queue size: {10 + i}).") for i in range(26)]
    return (
        [_link_line(11, "Discovered 1 component (system_impl.cpp:628)", "Debug")]
        + burst
        + [_link_line(13, "User callback queue overflown", "Error"),
           _link_line(40, "User callback queue slow (queue size: 10).")]
    )


def test_a_sitl_start_burst_is_not_budgeted_on_a_sim_flight(tmp_path):
    """int3 2026-12-12: PX4 SITL's first seconds after mavsdk_server discovered
    it gave 26 queue-slow lines in a nominal flight."""
    flight = _sitl_flight(tmp_path, "sim", _sitl_start_journal())
    report, failures = budget.check(flight, clean=True, max_per_min=60, min_count=20, max_warn_per_min=0.1,
                                    min_warn_count=1)
    assert report["sitl_start_queue_slow"] == 26
    # The overflow and the slow line 29 s after the discovery still count.
    assert report["warn_error"] == 2
    assert failures and "clean run" in failures[0]
    texts = [entry["template"] for entry in report["warnings"]]
    assert any("overflown" in text for text in texts)


def test_a_flight_controller_never_exempts_queue_slow_lines(tmp_path):
    for profile in ("real", "opti_track", "hil"):
        flight = _sitl_flight(tmp_path / profile, profile, _sitl_start_journal())
        report, _ = budget.check(flight, clean=True, max_per_min=60, min_count=20, max_warn_per_min=5)
        assert report["sitl_start_queue_slow"] == 0, profile
        assert report["warn_error"] == 28, profile


def test_a_boot_opened_sim_flight_covers_the_discovery_before_its_journal(tmp_path):
    """The SIM harness starts SITL seconds before iii system boot opens the
    flight: the discovery line falls before the flight's journal copy."""
    # The journal copy may begin a moment before the flight's start stamp.
    burst = [f"2026-12-09T23:59:59.900000+00:00 iii bash[1]: [23:59:59|Warn ] User callback queue slow (queue size: 10)."]
    burst += [_link_line(3 + i % 4, f"User callback queue slow (queue size: {10 + i}).") for i in range(19)]
    flight = _sitl_flight(tmp_path / "boot", "sim", burst, reason="iii_boot")
    report, failures = budget.check(flight, clean=True, max_per_min=60, min_count=20, max_warn_per_min=5)
    assert report["sitl_start_queue_slow"] == 20 and report["warn_error"] == 0 and failures == []
    # A flight a cut opened has no SITL start at its beginning.
    flight = _sitl_flight(tmp_path / "cut", "sim", burst, reason="cut")
    report, _ = budget.check(flight, clean=True, max_per_min=60, min_count=20, max_warn_per_min=5)
    assert report["sitl_start_queue_slow"] == 0 and report["warn_error"] == 20


def test_the_profile_falls_back_to_the_flight_tree(tmp_path):
    flight = tmp_path / "sim" / "2026-12-10" / "2026-12-10_00-00-00Z"
    flight.mkdir(parents=True)
    assert budget.flight_profile(flight) == "sim"
    (flight / "flight.yaml").write_text("profile: opti_track\n")
    assert budget.flight_profile(flight) == "opti_track"


def test_a_rediscovery_right_after_a_heartbeat_timeout_stays_budgeted(tmp_path):
    """soak-1 2026-12-12 06:40:32: PX4 SITL's heartbeat stopped for 3 s under
    load mid-flight and the server rediscovered it at once: no SITL start."""
    journal = [
        _link_line(30, "heartbeats timed out (system_impl.cpp:391)", "Info "),
        _link_line(30, "Discovered 1 component (system_impl.cpp:628)", "Debug"),
    ] + [_link_line(31, f"User callback queue slow (queue size: {10 + i}).") for i in range(5)]
    flight = _sitl_flight(tmp_path, "sim", journal)
    report, _ = budget.check(flight, clean=True, max_per_min=60, min_count=20, max_warn_per_min=5)
    assert report["sitl_start_queue_slow"] == 0 and report["warn_error"] == 5
    # A SITL restart: the timeout (its teardown) long before the discovery.
    journal[0] = _link_line(0, "heartbeats timed out (system_impl.cpp:391)", "Info ")
    flight = _sitl_flight(tmp_path / "restart", "sim", journal)
    report, _ = budget.check(flight, clean=True, max_per_min=60, min_count=20, max_warn_per_min=5)
    assert report["sitl_start_queue_slow"] == 5 and report["warn_error"] == 0


def test_a_deep_queue_at_a_sitl_start_still_counts(tmp_path):
    """The leaked connection-state fan-out (2026-12-11) reached 98 at SITL
    starts; the SITL-start flood itself peaked at 27."""
    journal = [_link_line(11, "Discovered 1 component (system_impl.cpp:628)", "Debug")]
    journal += [_link_line(12, f"User callback queue slow (queue size: {size}).") for size in range(10, 99)]
    flight = _sitl_flight(tmp_path, "sim", journal)
    report, _ = budget.check(flight, clean=True, max_per_min=60, min_count=20, max_warn_per_min=5)
    assert report["sitl_start_queue_slow"] == 40 and report["warn_error"] == 49
