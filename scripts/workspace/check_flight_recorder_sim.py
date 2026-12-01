#!/usr/bin/env python3
"""SIM check: the flight recorder records a flight by itself, in segments.

Run inside the devcontainer with a SIM stack booted and started (PX4 SITL with
the III runtime) and a mission selected, from the workspace root:

    python3 scripts/workspace/check_flight_recorder_sim.py

It flies the simulated vehicle like a pilot would, over ROS 2 (uXRCE-DDS), and
watches the recorder's status service and its recordings:

1. Armed on the ground: nothing records (arming alone never does).
2. After PX4's own takeoff: a `manual` recording, started by takeoff.
3. Mission requested (RC switch position, PX4 Mission): a recording named by
   the selected mission's catalog id, started by mission_started.
4. Hold ends the mission: `manual` again, started by mission_ended.
5. Land: recording stops about 2 s after landing.
6. The recordings are in flight-data/sim/rosbags/ as <date>/<segment>/<start>Z/
   with a finished bag and segment.yaml, one flight id, and each segment
   opened before the previous one closed (no gap).
7. The Runtime API stages PX4's log of the flight in
   flight-data/sim/px4-logs/<date>/<start>Z.ulg after the disarm.

Exit status 0 when every check passed. It flies the simulated vehicle only.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sys
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
from px4_msgs.msg import VehicleCommand, VehicleStatus
from iii_drone_interfaces.srv import GetRosbagRecordingStatus
import yaml

AUTO_MISSION = VehicleStatus.NAVIGATION_STATE_AUTO_MISSION
AUTO_LOITER = VehicleStatus.NAVIGATION_STATE_AUTO_LOITER
STATUS_SERVICE = "/mission/rosbag_recorder/recording_status"


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class Check(Node):
    def __init__(self) -> None:
        super().__init__("check_flight_recorder_sim")
        qos = QoSProfile(
            reliability=ReliabilityPolicy.BEST_EFFORT,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
            history=HistoryPolicy.KEEP_LAST,
            depth=1,
        )
        self.status: VehicleStatus | None = None
        self.create_subscription(VehicleStatus, "/fmu/out/vehicle_status_v1", self._on_status, qos)
        self.publisher = self.create_publisher(VehicleCommand, "/fmu/in/vehicle_command", 10)
        self.recorder = self.create_client(GetRosbagRecordingStatus, STATUS_SERVICE)
        self.failures: list[str] = []
        self.recordings: list[str] = []

    def _on_status(self, message: VehicleStatus) -> None:
        self.status = message

    def command(self, command: int, param1: float = 0.0) -> None:
        message = VehicleCommand()
        message.timestamp = int(self.get_clock().now().nanoseconds / 1000)
        message.command = command
        message.param1 = float(param1)
        for name in ("param2", "param3", "param4", "param5", "param6", "param7"):
            setattr(message, name, float("nan"))
        message.target_system = 0
        message.target_component = 0
        message.source_system = 1
        message.source_component = 1
        message.from_external = True
        self.publisher.publish(message)

    def recorder_status(self) -> GetRosbagRecordingStatus.Response | None:
        future = self.recorder.call_async(GetRosbagRecordingStatus.Request())
        rclpy.spin_until_future_complete(self, future, timeout_sec=3.0)
        return future.result()

    def spin_for(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            rclpy.spin_once(self, timeout_sec=0.05)

    def wait(self, predicate, timeout: float, what: str) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            rclpy.spin_once(self, timeout_sec=0.05)
            if self.status is not None and predicate(self.status):
                return True
        self.fail(f"timed out after {timeout:.0f} s waiting for {what}")
        return False

    def wait_recorder(self, predicate, timeout: float, what: str):
        deadline = time.monotonic() + timeout
        status = None
        while time.monotonic() < deadline:
            status = self.recorder_status()
            if status is not None and predicate(status):
                if status.recording and status.recording_id and status.recording_id not in self.recordings:
                    self.recordings.append(status.recording_id)
                self.show(status)
                return status
            self.spin_for(0.5)
        self.fail(f"timed out after {timeout:.0f} s waiting for the recorder: {what}")
        if status is not None:
            self.show(status)
        return None

    def fail(self, message: str) -> None:
        self.failures.append(message)
        print(f"FAIL: {message}", flush=True)

    @staticmethod
    def show(status) -> None:
        if status.recording:
            print(f"  recorder: {status.segment} ({status.start_reason}) {status.recording_id} "
                  f"flight {status.flight_id}", flush=True)
        else:
            print(f"  recorder: idle (airborne={status.airborne} mission={status.mission_active})"
                  + (f" error: {status.error}" if status.error else ""), flush=True)


def armed(status: VehicleStatus) -> bool:
    return status.arming_state == VehicleStatus.ARMING_STATE_ARMED


def check_on_disk(check: Check, root: Path) -> None:
    print("6. The recordings on disk", flush=True)
    segments = []
    for recording_id in check.recordings:
        path = root / recording_id
        parts = recording_id.split("/")
        if len(parts) != 3:
            check.fail(f"{recording_id} is not <date>/<segment>/<start>Z")
            continue
        if not (path / "metadata.yaml").is_file() or not list(path.glob("*.mcap")):
            check.fail(f"{recording_id} has no finished bag")
        segment_file = path / "segment.yaml"
        if not segment_file.is_file():
            check.fail(f"{recording_id} has no segment.yaml")
            continue
        segment = yaml.safe_load(segment_file.read_text()) or {}
        if segment.get("segment") != parts[1]:
            check.fail(f"{recording_id}: segment.yaml says segment {segment.get('segment')!r}")
        if not segment.get("ended_at") or not segment.get("end_reason"):
            check.fail(f"{recording_id}: segment.yaml has no end")
        segments.append((recording_id, segment))
        print(f"  ok: {recording_id}: {segment.get('start_reason')} -> {segment.get('end_reason')}", flush=True)
    if len({segment.get("flight_id") for _, segment in segments}) > 1:
        check.fail("the segments of one flight have different flight ids")
    for (previous_id, previous), (next_id, following) in zip(segments, segments[1:]):
        if _time(str(following["started_at"])) > _time(str(previous["ended_at"])):
            check.fail(f"a gap between {previous_id} and {next_id}")
    if root.parts[-3:-2] != ("flight-data",) or root.name != "rosbags":
        check.fail(f"the recorder writes to {root}, not flight-data/<profile>/rosbags")
    expected_ends = ["mission_started", "mission_ended", "landed"]
    if [segment.get("end_reason") for _, segment in segments] != expected_ends:
        check.fail(f"end reasons {[s.get('end_reason') for _, s in segments]}, expected {expected_ends}")


def check_px4_log(check: Check, logs: Path, before: set[Path], timeout: float = 120.0) -> None:
    print(f"7. PX4's log staged in {logs}", flush=True)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        new = sorted(set(logs.rglob("*.ulg")) - before)
        if new:
            print(f"  ok: {new[-1].relative_to(logs)} ({new[-1].stat().st_size / 1e6:.1f} MB)", flush=True)
            return
        check.spin_for(2.0)
    check.fail(f"no new PX4 log in {logs} within {timeout:.0f} s of the disarm")


def main() -> int:
    rclpy.init()
    check = Check()
    if not check.wait(lambda status: True, 20, "PX4's vehicle status"):
        return 2
    if not check.recorder.wait_for_service(timeout_sec=10.0):
        print(f"FAIL: {STATUS_SERVICE} is not offered; is the runtime started?", flush=True)
        return 2
    initial = check.recorder_status()
    if initial is None or initial.recording:
        check.fail("the recorder must be idle on the ground before the check")
    root = Path(initial.artifact_root) if initial is not None else Path("/home/iii/ws/flight-data/sim/rosbags")
    px4_logs = root.parent / "px4-logs"
    logs_before = set(px4_logs.rglob("*.ulg"))

    print("1. Armed on the ground", flush=True)
    check.command(VehicleCommand.VEHICLE_CMD_COMPONENT_ARM_DISARM, 1.0)
    check.wait(armed, 10, "armed")
    check.spin_for(3.0)
    status = check.recorder_status()
    if status is None or status.recording:
        check.fail("arming alone started a recording")
    else:
        print("  ok: armed, not recording", flush=True)

    print("2. Take off", flush=True)
    check.command(VehicleCommand.VEHICLE_CMD_NAV_TAKEOFF)
    check.wait_recorder(lambda s: s.recording and s.segment == "manual" and s.start_reason == "takeoff",
                        30, "manual segment started by takeoff")
    check.wait(lambda status: status.nav_state == AUTO_LOITER, 60, "takeoff finished (Hold)")

    print("3. Mission", flush=True)
    check.command(VehicleCommand.VEHICLE_CMD_SET_NAV_STATE, AUTO_MISSION)
    mission = check.wait_recorder(
        lambda s: s.recording and s.mission_active and s.segment == s.mission_id
        and s.start_reason == "mission_started",
        15, "the mission's segment started by mission_started",
    )
    check.spin_for(5.0)

    print("4. Hold ends the mission", flush=True)
    check.command(VehicleCommand.VEHICLE_CMD_SET_NAV_STATE, AUTO_LOITER)
    if mission is not None:
        check.wait_recorder(lambda s: s.recording and s.segment == "manual" and s.start_reason == "mission_ended",
                            20, "manual segment started by mission_ended")

    print("5. Land", flush=True)
    check.command(VehicleCommand.VEHICLE_CMD_NAV_LAND)
    check.wait(lambda status: not armed(status), 120, "landed and disarmed")
    check.wait_recorder(lambda s: not s.recording, 15, "recording stopped after landing")

    check_on_disk(check, root)
    check_px4_log(check, px4_logs, logs_before)
    rclpy.shutdown()
    if check.failures:
        print(f"RESULT: FAILED ({len(check.failures)} check(s))", flush=True)
        return 1
    print("RESULT: PASSED", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
