"""Deadlines that wait on the vehicle's progress, in the vehicle's time.

A wait for PX4, the vehicle or the simulated world (take-off, a pose, a mode,
a stable health report, perception) judges how far the vehicle has come. In a
SIM or HIL run Gazebo and PX4 run in lockstep and may run slower than real
time (a loaded workstation): on the wall clock such a wait then expires
early. VehicleDeadline measures it in simulation time read from /clock when
the Runtime API proves a SIM or HIL runtime and /clock is live, and on the
monotonic clock otherwise, so a real aircraft is unchanged. A simulation that
stops (Gazebo paused) cannot hold a wait forever: it also ends after
WALL_CAP_FACTOR x its timeout of wall time.

Waits on I/O and processes (a message, a service, a publisher match, a daemon)
stay on the monotonic clock.
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from typing import Callable, Optional

# A sim-time deadline also ends after this many times its timeout of wall time
# (supports a simulation down to 0.1 x real time).
WALL_CAP_FACTOR = 10.0
# /clock counts as live while its last message is at most this old (wall).
CLOCK_LIVE_S = 2.0

SimNow = Callable[[], Optional[float]]


class VehicleDeadline:
    """A timeout in the vehicle's time: simulation seconds when ``sim_now``
    returns one at creation, else monotonic seconds."""

    def __init__(
        self,
        timeout_sec: float,
        sim_now: SimNow | None = None,
        *,
        wall_now: Callable[[], float] = time.monotonic,
    ) -> None:
        self.timeout_sec = max(0.0, float(timeout_sec))
        self._wall_now = wall_now
        start = sim_now() if sim_now is not None else None
        self._sim_now = sim_now if start is not None else None
        self._last_sim = start
        self._start = start if start is not None else wall_now()
        self._wall_cap = wall_now() + (
            max(self.timeout_sec * WALL_CAP_FACTOR, self.timeout_sec + 30.0)
            if self._sim_now is not None else self.timeout_sec
        )

    @property
    def simulated(self) -> bool:
        """True when the deadline runs on simulation time."""
        return self._sim_now is not None

    def now(self) -> float:
        """The deadline's clock: simulation seconds or monotonic seconds."""
        if self._sim_now is None:
            return self._wall_now()
        sim = self._sim_now()
        if sim is not None:
            self._last_sim = sim
        return float(self._last_sim)

    def elapsed(self) -> float:
        return max(0.0, self.now() - self._start)

    def remaining(self) -> float:
        """Seconds of the deadline's clock left (an upper bound for a wall wait)."""
        return max(0.0, self.timeout_sec - self.elapsed())

    def expired(self) -> bool:
        return self.elapsed() >= self.timeout_sec or self._wall_now() >= self._wall_cap


class SimClock:
    """The latest /clock, on a node of its own spun by its own thread."""

    def __init__(self) -> None:
        import rclpy
        from rclpy.executors import SingleThreadedExecutor
        from rclpy.node import Node
        from rclpy.qos import qos_profile_sensor_data
        from rosgraph_msgs.msg import Clock

        if not rclpy.ok():
            rclpy.init(args=None)
        self._lock = threading.Lock()
        self._sim: Optional[float] = None
        self._received_at: Optional[float] = None
        self._node = Node(
            f"iii_drone_agent_sim_clock_{os.getpid()}_{uuid.uuid4().hex[:8]}",
            start_parameter_services=False,
        )
        self._node.create_subscription(Clock, "/clock", self._on_clock, qos_profile_sensor_data)
        self._executor = SingleThreadedExecutor()
        self._executor.add_node(self._node)
        self._thread = threading.Thread(target=self._spin, daemon=True)
        self._thread.start()

    def _spin(self) -> None:
        try:
            self._executor.spin()
        except Exception:  # shutdown
            pass

    def _on_clock(self, message) -> None:
        with self._lock:
            self._sim = message.clock.sec + message.clock.nanosec * 1e-9
            self._received_at = time.monotonic()

    def now(self) -> Optional[float]:
        """Simulation seconds while /clock is live, else None."""
        with self._lock:
            if self._received_at is None or time.monotonic() - self._received_at > CLOCK_LIVE_S:
                return None
            return self._sim

    def wait_live(self, timeout_sec: float) -> bool:
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            if self.now() is not None:
                return True
            time.sleep(0.05)
        return self.now() is not None

    def close(self) -> None:
        try:
            self._executor.shutdown()
            self._node.destroy_node()
        except Exception:
            pass
