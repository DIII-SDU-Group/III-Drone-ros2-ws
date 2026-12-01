#!/usr/bin/env python3
"""SIM check: the RC switch's Mission position starts the selected mission.

Run inside the devcontainer with a SIM stack booted and started (PX4 SITL with
the III runtime), from the workspace root:

    python3 scripts/workspace/check_mission_switch_sim.py

It talks to PX4 over ROS 2 (uXRCE-DDS) like the RC switch would, requesting
PX4's Mission mode (nav_state 3, what COM_FLTMODE6 = 3 selects):

1. Disarmed: PX4 shows III Mission and nothing starts (it only acts armed).
2. After PX4's own takeoff: III Mission runs first, then within about 1 s the
   selected mission's owned mode, with the mission's mode executor in charge.
3. Hold ends the mission; PX4 lands and disarms.

Exit status 0 when every check passed. It flies the simulated vehicle only.
"""

from __future__ import annotations

import sys
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
from px4_msgs.msg import VehicleCommand, VehicleStatus

AUTO_MISSION = VehicleStatus.NAVIGATION_STATE_AUTO_MISSION
AUTO_LOITER = VehicleStatus.NAVIGATION_STATE_AUTO_LOITER
EXTERNAL = range(23, 31)  # NAVIGATION_STATE_EXTERNAL1..8


class Check(Node):
    def __init__(self) -> None:
        super().__init__("check_mission_switch_sim")
        qos = QoSProfile(
            reliability=ReliabilityPolicy.BEST_EFFORT,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
            history=HistoryPolicy.KEEP_LAST,
            depth=1,
        )
        self.status: VehicleStatus | None = None
        self.create_subscription(VehicleStatus, "/fmu/out/vehicle_status_v1", self._on_status, qos)
        self.publisher = self.create_publisher(VehicleCommand, "/fmu/in/vehicle_command", 10)
        self.failures: list[str] = []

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

    def fail(self, message: str) -> None:
        self.failures.append(message)
        print(f"FAIL: {message}", flush=True)

    def show(self, label: str) -> None:
        status = self.status
        print(
            f"  {label}: nav_state={status.nav_state} executor_in_charge={status.executor_in_charge} "
            f"armed={status.arming_state == VehicleStatus.ARMING_STATE_ARMED}",
            flush=True,
        )


def armed(status: VehicleStatus) -> bool:
    return status.arming_state == VehicleStatus.ARMING_STATE_ARMED


def main() -> int:
    rclpy.init()
    check = Check()
    if not check.wait(lambda status: True, 20, "PX4's vehicle status"):
        return 2
    check.show("start")

    print("1. Mission requested while disarmed", flush=True)
    check.command(VehicleCommand.VEHICLE_CMD_SET_NAV_STATE, AUTO_MISSION)
    if check.wait(lambda status: status.nav_state in EXTERNAL, 5, "III Mission selected"):
        switch_mode = check.status.nav_state
        check.spin_for(3.0)
        check.show("3 s later")
        if check.status.nav_state != switch_mode or check.status.executor_in_charge != 0 or armed(check.status):
            check.fail("something started while disarmed")
        else:
            print(f"  ok: III Mission (nav_state {switch_mode}) selected, nothing started", flush=True)
    check.command(VehicleCommand.VEHICLE_CMD_SET_NAV_STATE, AUTO_LOITER)
    check.wait(lambda status: status.nav_state == AUTO_LOITER, 5, "Hold")

    print("2. Take off with PX4, then Mission requested", flush=True)
    check.command(VehicleCommand.VEHICLE_CMD_COMPONENT_ARM_DISARM, 1.0)
    check.wait(armed, 10, "armed")
    check.command(VehicleCommand.VEHICLE_CMD_NAV_TAKEOFF)
    check.wait(lambda status: status.nav_state == VehicleStatus.NAVIGATION_STATE_AUTO_TAKEOFF, 10, "takeoff")
    check.wait(lambda status: status.nav_state == AUTO_LOITER, 60, "takeoff finished (Hold)")
    check.show("airborne")
    requested = time.monotonic()
    check.command(VehicleCommand.VEHICLE_CMD_SET_NAV_STATE, AUTO_MISSION)
    if check.wait(lambda status: status.nav_state in EXTERNAL, 5, "III Mission active"):
        switch_mode = check.status.nav_state
        check.show("III Mission")
        if check.wait(
            lambda status: status.nav_state in EXTERNAL
            and status.nav_state != switch_mode
            and status.executor_in_charge != 0,
            6,
            "the owned mode with the executor in charge",
        ):
            delay = time.monotonic() - requested
            check.show("mission")
            print(
                f"  ok: owned mode nav_state {check.status.nav_state} with executor "
                f"{check.status.executor_in_charge} in charge, {delay:.1f} s after the request",
                flush=True,
            )
            if delay < 0.9:
                check.fail(f"the hand-over came after {delay:.1f} s, before the 1 s hold")
    check.spin_for(3.0)

    print("3. Hold ends it; land", flush=True)
    check.show("before Hold")
    if check.status is not None and check.status.nav_state not in EXTERNAL:
        # The mission ended by itself (its executor may still be in charge in
        # Hold), so the user's Hold below does not end a running mission.
        print("  note: the mission was no longer running before Hold", flush=True)
    check.command(VehicleCommand.VEHICLE_CMD_SET_NAV_STATE, AUTO_LOITER)
    # The vehicle may already be in Hold; wait for PX4 to act on this request.
    if check.wait(
        lambda status: status.nav_state == AUTO_LOITER and status.executor_in_charge == 0,
        5,
        "Hold with the executor no longer in charge",
    ):
        check.show("Hold")
    check.command(VehicleCommand.VEHICLE_CMD_NAV_LAND)
    check.wait(lambda status: not armed(status), 120, "landed and disarmed")
    check.show("end")

    rclpy.shutdown()
    if check.failures:
        print(f"RESULT: FAILED ({len(check.failures)} check(s))", flush=True)
        return 1
    print("RESULT: PASSED", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
