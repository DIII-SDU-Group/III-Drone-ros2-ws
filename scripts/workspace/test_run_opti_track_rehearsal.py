"""Offline tests for the OptiTrack rehearsal's log judgement."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_opti_track_rehearsal as rehearsal  # noqa: E402


def write(path: Path, text: str, mtime: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    os.utime(path, (mtime, mtime))


def test_log_scan_reads_the_flights_node_and_journal_logs(tmp_path: Path) -> None:
    since = 1790575300.0
    flight = tmp_path / "2026-12-02" / "2026-12-02_14-02-10Z" / "logs"
    write(flight / "mission_executor" / "output.log",
          "[INFO] [1790575300.5] [mission_executor]: up\n"
          "[WARN] [1790575301.2] [mission_executor]: slow\n"
          "[WARN] [1790575200.0] [mission_executor]: before the run\n", since + 10)
    write(flight / "journal" / "runtime_api.log",
          "2026-12-02T14:02:11+00:00 iii iii-runtime-api[7]: [ERROR] [1790575302.3] [runtime_api]: broken\n"
          "2026-12-02T14:02:11+00:00 iii iii-system-daemon[8]: [WARN] [1790575301.2] [mission_executor]: slow\n",
          since + 10)
    # An older flight, the ground computer's GUI log and PX4 files are not scanned.
    write(tmp_path / "2026-12-01" / "2026-12-01_10-00-00Z" / "logs" / "tf" / "output.log",
          "[ERROR] [1790575305.0] [tf]: old file\n", since - 100)
    write(tmp_path / "logs" / "ground" / "latest.log", "[ERROR] [1790575303.0] [gui]: x\n", since + 10)
    write(flight.parent / "px4" / "x.log", "[ERROR] [1790575304.0] [px4]: x\n", since + 10)

    script = rehearsal.log_scan_script(str(tmp_path), since)
    result = subprocess.run([sys.executable, "-"], input=script, capture_output=True, text=True, check=True)

    # One finding per line: the walk order decides which file reports a duplicate.
    findings = sorted(json.loads(result.stdout), key=lambda item: item["line"])
    assert [item["line"] for item in findings] == [
        "[ERROR] [1790575302.3] [runtime_api]: broken", "[WARN] [1790575301.2] [mission_executor]: slow"]
    assert findings[0] == {"node": "journal/runtime_api", "level": "ERROR",
                           "line": "[ERROR] [1790575302.3] [runtime_api]: broken"}


def test_log_scan_keeps_the_recorders_info_loss_total(tmp_path: Path) -> None:
    # flight_recorder logs the transport-loss total at INFO when no reliable
    # topic has a gap (N70); the metric still needs it, the per-topic INFO lines not.
    since = 1790575300.0
    flight = tmp_path / "2026-12-02" / "2026-12-02_14-02-10Z" / "logs"
    write(flight / "ros2_bag" / "output.log",
          "[INFO] [1790575301.0] [rosbag2_recorder]: Messages lost on the transport layer on '/fmu/out/x' "
          "(best effort): 2; a best-effort sample that does not arrive is not resent\n"
          "[INFO] [1790575301.1] [rosbag2_recorder]: Number of messages lost on the transport layer: 2 "
          "(reliable topics 0, best-effort topics 2; not counted: 1 published before a publisher match)\n",
          since + 10)
    script = rehearsal.log_scan_script(str(tmp_path), since)
    result = subprocess.run([sys.executable, "-"], input=script, capture_output=True, text=True, check=True)
    items = json.loads(result.stdout)
    assert [item["level"] for item in items] == ["INFO"]
    assert rehearsal.RECORDING_LOSS.search(items[0]["line"]).group(1) == "2"


def test_log_scan_of_a_missing_tree_finds_nothing(tmp_path: Path) -> None:
    script = rehearsal.log_scan_script(str(tmp_path / "absent"), 0.0)
    result = subprocess.run([sys.executable, "-"], input=script, capture_output=True, text=True, check=True)
    assert json.loads(result.stdout) == []


def test_expected_warnings_match_the_current_runtime_lines() -> None:
    # W7 subset (ref ddc916d): the canonical-mission refusal is now logged by
    # MissionExecutorNode, and a SIM workspace switched to opti_track logs that
    # its stored sim selection is not used; both are the rehearsal design.
    lines = [
        "[WARN] [1796916623.091200144] [mission.mission_executor.mission_executor]: MissionExecutorNode: "
        "mission selection refused: mission catalog ID inspection-production is not available in the "
        "opti_track profile",
        "[WARN] [1796918000.0] [mission.mission_executor.mission_executor]: Mission selection: the stored "
        "mission selection reach-charge-leave-experimental was made in the sim profile, not in opti_track; "
        "the profile default runs",
    ]
    for line in lines:
        assert any(pattern.search(line) for pattern in rehearsal.EXPECTED_WARNINGS), line
    # A real refusal of another mission is not hidden.
    assert not any(pattern.search("mission catalog ID opti-track-cycle is not available in the opti_track profile")
                   for pattern in rehearsal.EXPECTED_WARNINGS)
