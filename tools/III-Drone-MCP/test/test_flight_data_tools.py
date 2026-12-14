import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from iii_drone_mcp import flight_layout
from iii_drone_mcp.agent_tools import DroneAgentTools
from iii_drone_mcp.mcp_server import DroneMcpServer
from iii_drone_mcp.mission_scenario_suite import MissionScenarioSuite, ScenarioAttempt, SuiteFailure


def _flight(root: Path, profile: str, flight_id: str, *, record: dict | None = None, events=(), bag=True) -> Path:
    path = root / profile / flight_id[:10] / flight_id
    path.mkdir(parents=True)
    meta = {"id": flight_id, "profile": profile, "started_at": flight_id[:10] + "T" + flight_id[11:19].replace("-", ":") + "Z"}
    meta.update(record or {})
    (path / "flight.yaml").write_text(yaml.safe_dump(meta), encoding="utf-8")
    (path / "timeline.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events) + "not json\n", encoding="utf-8")
    if bag:
        (path / "rosbag").mkdir()
        (path / "rosbag" / "rosbag_0.mcap").write_bytes(b"\x89MCAP0\r\n")
        (path / "rosbag" / "metadata.yaml").write_text("rosbag2_bagfile_information: {}\n", encoding="utf-8")
    (path / "logs" / "mission_executor").mkdir(parents=True)
    (path / "logs" / "mission_executor" / "output.log").write_text("[INFO] up\n", encoding="utf-8")
    return path


MISSION_EVENTS = [
    {"t": "2026-12-01T10:00:00Z", "event": "flight_opened", "reason": "cut", "previous": "2026-12-01_09-00-00Z"},
    {"t": "2026-12-01T10:01:00Z", "event": "armed"},
    {"t": "2026-12-01T10:01:05Z", "event": "takeoff"},
    {"t": "2026-12-01T10:02:00Z", "event": "mission_started", "mission_id": "inspection-production"},
    {"t": "2026-12-01T10:05:00Z", "event": "mission_ended", "mission_id": "inspection-production", "result": "hold"},
    {"t": "2026-12-01T10:06:00Z", "event": "landed"},
    {"t": "2026-12-01T10:06:02Z", "event": "disarmed"},
    {"t": "2026-12-01T10:06:02Z", "event": "flight_closed", "reason": "cut"},
]


def _tree(root: Path) -> None:
    # A flight cut off by a daemon restart, a flown flight with a mission,
    # a ground-only flight, and the open flight; plus a ground log and
    # unclaimed PX4 logs that are not flights.
    _flight(root, "sim", "2026-12-01_09-00-00Z", record={"start_reason": "iii_boot"})
    _flight(root, "sim", "2026-12-01_10-00-00Z", events=MISSION_EVENTS, record={
        "start_reason": "cut", "ended_at": "2026-12-01T10:06:02Z", "end_reason": "cut", "flown": True,
        "takeoffs": 1, "missions": ["inspection-production"],
        "px4_logs": [{"file": "2026-12-01_10-01-00Z.ulg", "size": 10, "state": "pulled"}]})
    _flight(root, "sim", "2026-12-01_10-06-02Z", record={
        "start_reason": "cut", "ended_at": "2026-12-01T10:07:00Z", "end_reason": "cut", "flown": False})
    _flight(root, "sim", "2026-12-01_10-07-00Z", record={"start_reason": "cut"}, bag=False)
    _flight(root, "hil", "2026-12-01_08-00-00Z", record={"ended_at": "2026-12-01T08:30:00Z", "flown": True})
    (root / "sim" / "logs" / "ground").mkdir(parents=True)
    (root / "sim" / "unknown" / "px4").mkdir(parents=True)
    (root / "sim" / "2026-12-01" / "not-a-flight").mkdir()


def test_list_flights_reads_records_and_marks_open_and_cut_off(tmp_path):
    _tree(tmp_path)

    rows = flight_layout.list_flights(tmp_path, "sim")

    assert [row["id"] for row in rows] == [
        "2026-12-01_09-00-00Z", "2026-12-01_10-00-00Z", "2026-12-01_10-06-02Z", "2026-12-01_10-07-00Z"]
    cut_off, mission, ground, current = rows
    assert cut_off["cut_off"] and not cut_off["open"] and cut_off["end_bound"] == mission["started_at"]
    assert current["open"] and current["end_bound"] is None and current["rosbag"]["exists"] is False
    assert mission["flown"] and mission["takeoffs"] == 1 and mission["missions"] == ["inspection-production"]
    assert mission["rosbag"]["finished"] and mission["rosbag"]["mcap_files"] == ["rosbag_0.mcap"]
    assert mission["path"] == "sim/2026-12-01/2026-12-01_10-00-00Z"
    assert ground["flown"] is False
    assert len(flight_layout.list_flights(tmp_path)) == 5
    assert flight_layout.list_flights(tmp_path / "absent") == []


def test_select_flights_by_overlap_flown_and_mission(tmp_path):
    _tree(tmp_path)
    rows = flight_layout.list_flights(tmp_path, "sim")

    window = flight_layout.select_flights(rows, since="2026-12-01T10:03:00Z", until="2026-12-01T10:06:30Z")
    later = flight_layout.select_flights(rows, since="2026-12-01T12:00:00Z")
    flown = flight_layout.select_flights(rows, flown_only=True)
    mission = flight_layout.select_flights(rows, mission_id="inspection-production")

    assert [row["id"] for row in window] == ["2026-12-01_10-00-00Z", "2026-12-01_10-06-02Z"]
    assert [row["id"] for row in later] == ["2026-12-01_10-07-00Z"]  # the open flight reaches to now
    assert [row["id"] for row in flown] == [row["id"] for row in mission] == ["2026-12-01_10-00-00Z"]


def test_find_flight_by_id_path_latest_and_open(tmp_path):
    _tree(tmp_path)
    rows = flight_layout.list_flights(tmp_path, "sim")

    assert flight_layout.find_flight(rows, "latest")["id"] == "2026-12-01_10-00-00Z"
    assert flight_layout.find_flight(rows, "open")["id"] == "2026-12-01_10-07-00Z"
    assert flight_layout.find_flight(rows, "sim/2026-12-01/2026-12-01_10-06-02Z")["id"] == "2026-12-01_10-06-02Z"
    assert flight_layout.find_flight(rows, "2026-12-01_09-00-00Z")["cut_off"] is True
    assert flight_layout.find_flight(rows, "nope") is None


def test_segments_from_the_timeline():
    record = {"started_at": "2026-12-01T10:00:00Z", "ended_at": "2026-12-01T10:06:02Z"}

    segments = flight_layout.segments(record, MISSION_EVENTS + [{"t": "2026-12-01T10:07:00Z", "event": "takeoff"}])

    kinds = [(s["kind"], s["detail"]) for s in segments]
    assert kinds[0] == ("ground", "before the first arm")
    assert ("airborne", "") in kinds and ("mission", "inspection-production (hold)") in kinds
    assert kinds[-1] == ("airborne", "(no end recorded)")
    assert segments[0]["end"] == "2026-12-01T10:01:00+00:00"


REBOOT_EVENTS = [
    {"t": "2026-12-01T10:00:00.000Z", "event": "flight_opened", "reason": "daemon_start", "previous": None},
    {"t": "2026-12-01T10:00:01.000Z", "event": "recording_started", "bag": "rosbag"},
    {"t": "2026-12-01T10:01:00.000Z", "event": "node_started", "node": "micro_xrce_dds_agent", "reason": "system start"},
    {"t": "2026-12-01T10:01:00.100Z", "event": "node_started", "node": "mission_executor", "reason": "system start"},
    {"t": "2026-12-01T10:02:00.000Z", "event": "node_stopped", "node": "mission_executor", "reason": "system stop"},
    {"t": "2026-12-01T10:02:10.000Z", "event": "px4_reboot", "forced": False},
    {"t": "2026-12-01T10:02:51.000Z", "event": "px4_reboot_completed", "seconds": 41.2, "heartbeat_after_seconds": 18.4},
    {"t": "2026-12-01T10:03:00.000Z", "event": "px4_log_listing", "reason": "link connected", "result": "listed",
     "tries": 3, "logs": 12, "new": 1},
    {"t": "2026-12-01T10:03:30.000Z", "event": "px4_sd_card", "reason": "link connected", "result": "read", "tries": 2},
    {"t": "2026-12-01T10:04:00.000Z", "event": "px4_reboot", "forced": True, "overridden": ["px4_log_blocking"]},
    {"t": "2026-12-01T10:07:00.000Z", "event": "px4_reboot_failed", "seconds": 180.0, "error": "no heartbeat"},
    {"t": "2026-12-01T10:08:00.000Z", "event": "px4_log_listing", "reason": "cut", "result": "failed", "tries": 5,
     "error": "MAVLink timeout"},
    {"t": "2026-12-01T10:08:30.000Z", "event": "px4_sd_card", "reason": "cut", "result": "failed", "tries": 5,
     "error": "no STORAGE_INFORMATION"},
    {"t": "2026-12-01T10:08:40.000Z", "event": "px4_clock_set", "offset_seconds": -3.2,
     "detail": "PX4 clock set from the onboard computer (it was 3 s behind UTC; no GPS time)"},
    {"t": "2026-12-01T10:08:50.000Z", "event": "clock_synchronized", "detail": "synced", "corrected_seconds": 75.0},
    {"t": "2026-12-01T10:08:55.000Z", "event": "px4_log_started_before_flight", "log_start": "2026-12-01T09:59:00Z",
     "file": "2026-12-01_09-59-00Z.ulg"},
    {"t": "2026-12-01T10:09:00.000Z", "event": "armed"},
    {"t": "2026-12-01T10:09:05.000Z", "event": "gripper_closed"},
    {"t": "2026-12-01T10:09:10.000Z", "event": "disarmed"},
    {"t": "2026-12-01T10:09:11.000Z", "event": "recording_stopped", "bag": "rosbag", "error": "exit 1"},
    {"t": "2026-12-01T10:09:11.000Z", "event": "flight_closed", "reason": "cut"},
]


def test_segments_show_reboots_listings_and_the_other_events():
    record = {"started_at": "2026-12-01T10:00:00Z", "ended_at": "2026-12-01T10:09:11Z"}

    segments = flight_layout.segments(record, REBOOT_EVENTS)

    ground = next(s for s in segments if s["kind"] == "ground")
    assert "event" not in ground and ground["end"] == "2026-12-01T10:09:00+00:00"
    by_event = {}
    for segment in segments:
        if segment is ground:
            continue
        assert segment["end"] is None
        by_event.setdefault(segment["event"], []).append(segment)
    assert [(s["kind"], s["detail"]) for s in by_event["px4_reboot"]] == [
        ("PX4", "reboot requested (iii px4 reboot)"),
        ("PX4", "reboot requested (iii px4 reboot), forced, overriding px4_log_blocking"),
    ]
    assert by_event["px4_reboot"][1]["fields"] == {"forced": True, "overridden": ["px4_log_blocking"]}
    completed = by_event["px4_reboot_completed"][0]
    assert completed["detail"] == "rebooted (planned) in 41 s; heartbeat back after 18 s"
    assert completed["fields"]["seconds"] == 41.2
    assert by_event["px4_reboot_failed"][0]["detail"] == "reboot failed after 3 min 0 s: no heartbeat"
    listed, failed = by_event["px4_log_listing"]
    assert listed["detail"] == "logs listed after 3 tries (link connected): 12 on PX4, 1 new"
    assert (listed["fields"]["result"], listed["fields"]["tries"]) == ("listed", 3)
    assert failed["detail"] == "log listing failed after 5 tries (cut): MAVLink timeout"
    assert (failed["fields"]["result"], failed["fields"]["tries"]) == ("failed", 5)
    read, unread = by_event["px4_sd_card"]
    assert read["detail"] == "SD card read after 2 tries (link connected)"
    assert unread["detail"] == "SD card read failed after 5 tries (cut): no STORAGE_INFORMATION"
    assert by_event["px4_clock_set"][0]["detail"].startswith("clock set from the onboard computer")
    assert by_event["clock_synchronized"][0]["detail"] == "onboard clock synchronized; times before corrected by 1 min 15 s"
    before = by_event["px4_log_started_before_flight"][0]
    # Placed at the PX4 log's start, before the flight's.
    assert before["start"] == "2026-12-01T09:59:00+00:00" and segments[0] is before and segments[1] is ground
    started, stopped = by_event["node_started"][0], by_event["node_stopped"][0]
    assert started["detail"] == "micro_xrce_dds_agent, mission_executor started (system start)"
    assert started["fields"] == {"nodes": ["micro_xrce_dds_agent", "mission_executor"], "reason": "system start"}
    assert stopped["detail"] == "mission_executor stopped (system stop)"
    assert [s["detail"] for s in by_event["armed"] + by_event["gripper_closed"] + by_event["disarmed"]] == [
        "armed", "closed", "disarmed"]
    assert by_event["recording_stopped"][0]["detail"] == "rosbag recording stopped: exit 1"
    assert "flight_opened" not in by_event and "flight_closed" not in by_event


def test_tool_timeline_carries_the_reboot_events(tmp_path):
    _flight(tmp_path, "hil", "2026-12-01_10-00-00Z", events=REBOOT_EVENTS,
            record={"ended_at": "2026-12-01T10:09:11Z", "end_reason": "cut"})

    timeline = _tools().flight_data("timeline", root=str(tmp_path), profile="hil", flight_id="2026-12-01_10-00-00Z")

    assert timeline.success
    events = [s.get("event") for s in timeline.data["segments"]]
    for name in ("px4_reboot", "px4_reboot_completed", "px4_reboot_failed", "px4_log_listing", "px4_sd_card"):
        assert name in events


def test_default_root_prefers_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("III_FLIGHT_DATA_ROOT", str(tmp_path))
    assert flight_layout.default_root() == tmp_path
    monkeypatch.delenv("III_FLIGHT_DATA_ROOT")
    monkeypatch.setenv("WORKSPACE_DIR", "/ws")
    assert flight_layout.default_root() == Path("/ws/flight-data")


def test_daemon_reply_is_unwrapped():
    assert flight_layout.unwrap_daemon_status({"flight_data": {"root": "/r"}}) == {"root": "/r"}
    assert flight_layout.unwrap_daemon_status({"root": "/r"}) == {"root": "/r"}
    assert flight_layout.unwrap_daemon_status(None) == {}


def _tools():
    return object.__new__(DroneAgentTools)


def test_tool_lists_and_reads_a_timeline(tmp_path):
    _tree(tmp_path)
    tools = _tools()

    listed = tools.flight_data("list", root=str(tmp_path), profile="sim", flown_only=True)
    timeline = tools.flight_data("timeline", root=str(tmp_path), profile="sim", flight_id="latest")

    assert listed.success and listed.data["count"] == 1 and listed.data["flown"] == 1
    assert timeline.success and timeline.data["flight"]["id"] == "2026-12-01_10-00-00Z"
    assert timeline.data["event_count"] == len(MISSION_EVENTS)
    assert timeline.data["record"]["end_reason"] == "cut"
    assert timeline.data["log_entities"] == ["mission_executor"]
    assert any(s["kind"] == "mission" for s in timeline.data["segments"])
    assert tools.flight_data("timeline", root=str(tmp_path), profile="sim", flight_id="nope").success is False


def test_tool_status_reads_the_runtime_api_then_the_daemon(monkeypatch):
    tools = _tools()
    state = {"root": "/home/iii/ws/flight-data", "profile": "sim", "flight": {"id": "F"},
             "recording": {"active": True}, "px4_log": {"state": "downloading", "file": "a.ulg", "blocking": True}}
    monkeypatch.setattr(flight_layout, "fetch_status", lambda url, timeout_sec: state)

    result = tools.flight_data("status")

    assert result.success and result.data["source"] == "runtime_api"
    assert "flight F open" in result.message and "(arming refused while it downloads)" in result.message

    def unavailable(url, timeout_sec):
        raise RuntimeError("Runtime API unavailable")

    monkeypatch.setattr(flight_layout, "fetch_status", unavailable)
    tools._daemon_request = lambda payload, timeout_sec: {"flight_data": state} if payload == {"command": "flight_data_status"} else None
    fallback = tools.flight_data("status")
    assert fallback.success and fallback.data["source"] == "system_daemon"
    assert fallback.data["errors"] == ["Runtime API unavailable"]

    def daemon_down(payload, timeout_sec):
        raise RuntimeError("socket missing")

    tools._daemon_request = daemon_down
    assert tools.flight_data("status").success is False


@pytest.mark.parametrize("command", ["start", "stop"])
def test_tool_refuses_start_and_stop_because_recording_is_automatic(command):
    result = _tools().flight_data(command)

    assert result.success is False and "automatically" in result.message


def test_flight_data_tool_replaces_the_rosbag_tool():
    server = DroneMcpServer(SimpleNamespace())

    assert "rosbag" not in server._tool_specs
    schema = server._tool_specs["flight_data"].input_schema
    assert schema["properties"]["command"]["enum"] == ["status", "list", "timeline"]


class _SuiteTools:
    def __init__(self, root: Path):
        self.root = root
        self.calls = []
        self.real = _tools()

    def flight_data(self, command, **kwargs):
        self.calls.append((command, kwargs))
        return self.real.flight_data(command, root=str(self.root), profile="sim", **kwargs)


def _suite(tools):
    suite = object.__new__(MissionScenarioSuite)
    suite.tools = tools
    return suite


def test_suite_finds_the_attempts_flight_and_its_mission(tmp_path):
    _tree(tmp_path)
    tools = _SuiteTools(tmp_path)
    attempt = ScenarioAttempt("low_inside_corridor", 1, 1, tmp_path, started_at="2026-12-01T10:01:30+00:00",
                              finished_at="2026-12-01T10:05:30+00:00", mission_id="inspection-production")

    _suite(tools)._assert_attempt_recorded(attempt)

    assert tools.calls[0] == ("list", {"since": "2026-12-01T10:01:30+00:00", "until": "2026-12-01T10:05:30+00:00", "limit": 0})
    assert [event["event"] for event in attempt.events] == ["flight_data_flights", "flight_data_mission_started"]


def test_suite_fails_when_the_mission_is_not_on_the_timeline(tmp_path):
    _tree(tmp_path)
    attempt = ScenarioAttempt("low_inside_corridor", 1, 1, tmp_path, started_at="2026-12-01T10:02:30+00:00",
                              finished_at="2026-12-01T10:05:30+00:00", mission_id="inspection-production")

    with pytest.raises(SuiteFailure, match="no mission_started for inspection-production"):
        _suite(_SuiteTools(tmp_path))._assert_attempt_recorded(attempt)


def test_suite_fails_without_a_recorded_flight(tmp_path):
    _tree(tmp_path)
    # Only the open flight, which has no bag, overlaps.
    attempt = ScenarioAttempt("low_inside_corridor", 1, 1, tmp_path, started_at="2026-12-01T11:00:00+00:00")

    with pytest.raises(SuiteFailure, match="no flight with a rosbag"):
        _suite(_SuiteTools(tmp_path))._assert_attempt_recorded(attempt)


def test_suite_without_a_catalog_mission_needs_only_the_bag(tmp_path):
    _tree(tmp_path)
    attempt = ScenarioAttempt("low_inside_corridor", 1, 1, tmp_path, started_at="2026-12-01T10:06:10+00:00",
                              finished_at="2026-12-01T10:06:40+00:00")

    _suite(_SuiteTools(tmp_path))._assert_attempt_recorded(attempt)

    assert attempt.events[0]["data"]["flights"][0]["id"] == "2026-12-01_10-06-02Z"

