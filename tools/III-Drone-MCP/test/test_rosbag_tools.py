from pathlib import Path
from types import MethodType, SimpleNamespace

import pytest
import yaml

from iii_drone_mcp import rosbag_layout
from iii_drone_mcp.agent_tools import DroneAgentTools, ToolResult
from iii_drone_mcp.mcp_server import DroneMcpServer
from iii_drone_mcp.mission_scenario_suite import MissionScenarioSuite, ScenarioAttempt, SuiteFailure


def _bag(root: Path, relative: str, *, metadata: dict | None = None, finished: bool = True) -> Path:
    path = root / relative
    path.mkdir(parents=True)
    (path / "recording_0.mcap").write_bytes(b"\x89MCAP0\r\n")
    if finished:
        (path / "metadata.yaml").write_text("rosbag2_bagfile_information: {}\n", encoding="utf-8")
    if metadata is not None:
        (path / "segment.yaml").write_text(yaml.safe_dump(metadata), encoding="utf-8")
    return path


def _flight(root: Path) -> None:
    _bag(root, "2026-12-01/manual/2026-12-01_09-59-50Z")
    _bag(
        root,
        "2026-12-01/inspection-production/2026-12-01_10-00-02Z",
        metadata={
            "segment": "inspection-production",
            "mission_id": "inspection-production",
            "flight_id": "flight-7",
            "started_at": "2026-12-01T10:00:02.250000+00:00",
            "start_reason": "mission_started",
            "ended_at": "2026-12-01T10:09:00+00:00",
            "end_reason": "mission_ended",
            "profile": "sim",
            "topics": ["/mission/status"],
        },
    )
    _bag(root, "2026-12-01/manual/2026-12-01_10-09-00Z", finished=False)
    # Neither the old flat names nor stray directories are recorder bags.
    (root / "inspection_20261201_100000").mkdir()
    (root / "2026-12-01" / "notes").mkdir()


def test_list_bags_reads_the_nested_layout_and_segment_metadata(tmp_path):
    _flight(tmp_path)

    rows = rosbag_layout.list_bags(tmp_path)

    assert [row["recording_id"] for row in rows] == [
        "2026-12-01/manual/2026-12-01_09-59-50Z",
        "2026-12-01/inspection-production/2026-12-01_10-00-02Z",
        "2026-12-01/manual/2026-12-01_10-09-00Z",
    ]
    mission = rows[1]
    assert mission["segment"] == "inspection-production"
    assert mission["mission_id"] == "inspection-production"
    assert mission["flight_id"] == "flight-7"
    assert mission["started_at"] == "2026-12-01T10:00:02.250000+00:00"
    assert mission["end_reason"] == "mission_ended"
    assert mission["finished"] is True
    assert mission["size_bytes"] > 0
    assert rows[2]["finished"] is False
    assert rows[0]["has_segment_metadata"] is False


def test_select_bags_picks_mission_segments_in_the_run_window(tmp_path):
    _flight(tmp_path)
    rows = rosbag_layout.list_bags(tmp_path)

    window = rosbag_layout.select_bags(rows, since="2026-12-01T10:00:00.900000Z", until="2026-12-01T10:10:00Z")
    missions = rosbag_layout.select_bags(rows, since="2026-12-01T10:00:00Z", missions_only=True)
    manual = rosbag_layout.select_bags(rows, segments=["manual"])
    later = rosbag_layout.select_bags(rows, since="2026-12-01T10:05:00Z", missions_only=True)

    assert [row["segment"] for row in window] == ["inspection-production", "manual"]
    assert [row["recording_id"] for row in missions] == ["2026-12-01/inspection-production/2026-12-01_10-00-02Z"]
    assert len(manual) == 2
    assert later == []


def test_since_is_compared_at_bag_name_resolution(tmp_path):
    _bag(tmp_path, "2026-12-01/manual/2026-12-01_10-00-00Z")

    rows = rosbag_layout.select_bags(rosbag_layout.list_bags(tmp_path), since="2026-12-01T10:00:00.700000+00:00")

    assert len(rows) == 1


def test_missing_artifact_root_lists_nothing(tmp_path):
    assert rosbag_layout.list_bags(tmp_path / "absent") == []


def test_default_root_is_the_profiles_flight_data(monkeypatch):
    monkeypatch.setenv("III_SYSTEM_PROFILE", "hil")
    assert rosbag_layout.default_artifact_root() == "/home/iii/ws/flight-data/hil/rosbags"
    assert rosbag_layout.default_artifact_root("sim") == "/home/iii/ws/flight-data/sim/rosbags"


def test_rosbag_tool_lists_where_the_recorder_writes(tmp_path):
    _flight(tmp_path)
    tools = object.__new__(DroneAgentTools)
    tools._rosbag_recorder_status = lambda **kwargs: SimpleNamespace(data={"artifact_root": str(tmp_path)})

    result = tools.rosbag("list", missions_only=True)

    assert result.data["artifact_root"] == str(tmp_path) and result.data["count"] == 1


@pytest.mark.parametrize("command", ["start", "stop"])
def test_rosbag_tool_refuses_start_and_stop_because_recording_is_automatic(command):
    tools = object.__new__(DroneAgentTools)

    result = tools.rosbag(command)

    assert result.success is False
    assert "automatic" in result.message


def test_rosbag_tool_lists_this_hosts_bags(tmp_path):
    _flight(tmp_path)
    tools = object.__new__(DroneAgentTools)

    result = tools.rosbag("list", artifact_root=str(tmp_path), missions_only=True)

    assert result.success is True
    assert result.data["count"] == 1
    assert result.data["recordings"][0]["segment"] == "inspection-production"


def test_rosbag_tool_status_reads_the_recorder_service():
    tools = object.__new__(DroneAgentTools)
    tools._rosbag_status_client = object()
    response = SimpleNamespace(
        recording=True,
        segment="manual",
        recording_id="2026-12-01/manual/2026-12-01_10-09-00Z",
        error="",
    )
    tools._call_service = MethodType(lambda _self, _client, _request, _timeout: response, tools)
    tools._message_to_nested_dict = MethodType(lambda _self, message: dict(vars(message)), tools)

    result = tools.rosbag("status")

    assert result.success is True
    assert result.data["segment"] == "manual"
    assert "2026-12-01/manual/2026-12-01_10-09-00Z" in result.message

    response.error = "no space left"
    assert tools.rosbag("status").success is False


def test_rosbag_tool_is_registered_without_start_or_stop():
    server = DroneMcpServer(SimpleNamespace())

    assert "rosbag_record" not in server._tool_specs
    schema = server._tool_specs["rosbag"].input_schema
    assert schema["properties"]["command"]["enum"] == ["status", "list"]


class _SuiteTools:
    def __init__(self, recordings):
        self.calls = []
        self.recordings = recordings

    def rosbag(self, command, **kwargs):
        self.calls.append((command, kwargs))
        if command == "status":
            return ToolResult(True, {"recording": True, "segment": "manual"}, "recording")
        return ToolResult(True, {"count": len(self.recordings), "recordings": self.recordings}, "listed")


def _suite(tools):
    suite = object.__new__(MissionScenarioSuite)
    suite.tools = tools
    return suite


def test_scenario_suite_locates_the_attempts_bags_instead_of_stopping_one(tmp_path):
    tools = _SuiteTools([{"recording_id": "2026-12-01/manual/2026-12-01_10-00-00Z"}])
    attempt = ScenarioAttempt("low_inside_corridor", 1, 1, tmp_path, started_at="2026-12-01T10:00:00+00:00")

    _suite(tools)._assert_attempt_recorded(attempt)

    assert tools.calls[0][0] == "status"
    assert tools.calls[1] == ("list", {"since": "2026-12-01T10:00:00+00:00", "limit": 0})
    assert [event["event"] for event in attempt.events] == ["rosbag_status", "rosbag_recordings"]


def test_scenario_suite_fails_when_the_attempt_was_not_recorded(tmp_path):
    attempt = ScenarioAttempt("low_inside_corridor", 1, 1, tmp_path)

    with pytest.raises(SuiteFailure, match="no rosbag recorded"):
        _suite(_SuiteTools([]))._assert_attempt_recorded(attempt)
