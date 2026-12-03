#!/usr/bin/env python3
"""SIM check: the system daemon keeps one flight record per flight (docs/flight-data.md).

Run inside the devcontainer from the workspace root, with:

- a SIM stack booted and started (PX4 SITL with the III runtime, ``iii system
  boot`` and ``iii system start``), the vehicle landed and disarmed;
- a mission selected in the mission catalog;
- optionally ``III_AUTO_STOP_AFTER_FLIGHT=1`` in the system daemon's
  environment (``sudo systemctl set-environment III_AUTO_STOP_AFTER_FLIGHT=1``
  then restart ``iii-system-daemon``), which makes SIM stop III at each cut as
  ``real`` and ``opti_track`` do. Without it the check stops III itself
  (``iii system stop``) once the flight is cut, as the auto stop would.

::

    python3 scripts/workspace/check_flight_recorder_sim.py [--mission-disarm-timeout SEC]

It flies the simulated vehicle like a pilot, over ROS 2 (uXRCE-DDS,
``/fmu/in/vehicle_command``), and reads the daemon's flight data state from the
Runtime API (``GET /cli/flight-data/status``) and the flights on disk:

(a) a flight is open from boot: flight.yaml, timeline flight_opened;
(b) arming alone keeps the same flight;
(c) takeoff, the selected mission (PX4 Mission = III Mission), Hold, land,
    disarm: the flight is cut once disarmed with no mission; its record says
    cut, flown, 1 takeoff, the mission; its timeline has armed, takeoff,
    mission_started/ended, landed, disarmed, flight_closed; a new flight
    opened at the cut (start_reason cut, previous = the old flight);
(d) the old flight's rosbag/ has metadata.yaml and mcap files, and
    logs/<node>/output.log exists for the running nodes;
(e) PX4's log of the flight is staged into its px4/ within --px4-log-timeout
    of the cut, and the status reported the download as blocking meanwhile;
(g) arming and disarming without a takeoff cuts a flight marked not flown;
(f) a disarm while the mission is active does not cut (needs a mission that
    lands and disarms mid-mission in SIM, e.g. on the line: pass
    --mission-disarm-timeout; skipped otherwise).

III is started again at the end unless --leave-stopped. Prints PASS, FAIL or
SKIP per check and a RESULT line; exit status 0 when nothing failed, 1 on a
failed check, 2 when a precondition is not met. It flies the simulated vehicle
only.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Iterable, Sequence

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "III-Drone-MCP"))
from iii_drone_mcp import flight_layout  # noqa: E402  (ROS-free)

FLIGHT_OPEN_REASONS = ("iii_boot", "cut", "daemon_start")


# --------------------------------------------------------------- pure helpers


def missing_in_order(events: Sequence[dict[str, Any]], expected: Iterable[Any]) -> list[str]:
    """The expected events not found, in order, as a subsequence of ``events``.

    An expected item is an event name or ``(name, {field: value})``.
    """
    missing: list[str] = []
    index = 0
    for item in expected:
        name, fields = (item, {}) if isinstance(item, str) else item
        position = next(
            (i for i in range(index, len(events))
             if events[i].get("event") == name and all(events[i].get(k) == v for k, v in fields.items())),
            None,
        )
        if position is None:
            missing.append(name + (f" {fields}" if fields else ""))
        else:
            index = position + 1
    return missing


def closed_record_problems(record: dict[str, Any], *, flown: bool, takeoffs: int | None = None,
                           mission_id: str | None = None) -> list[str]:
    """What is wrong with the record of a flight that a cut just closed."""
    problems = []
    if not record:
        return ["no flight.yaml"]
    if not record.get("ended_at"):
        problems.append("no ended_at")
    if record.get("end_reason") != "cut":
        problems.append(f"end_reason {record.get('end_reason')!r}, not cut")
    if bool(record.get("flown")) != flown:
        problems.append(f"flown {record.get('flown')!r}, expected {flown}")
    if takeoffs is not None and int(record.get("takeoffs") or 0) != takeoffs:
        problems.append(f"takeoffs {record.get('takeoffs')!r}, expected {takeoffs}")
    if mission_id and mission_id not in (record.get("missions") or []):
        problems.append(f"missions {record.get('missions')!r} lack {mission_id}")
    return problems


def opened_at_cut_problems(record: dict[str, Any], events: Sequence[dict[str, Any]], previous: str) -> list[str]:
    """What is wrong with the flight a cut opened after ``previous``."""
    problems = []
    if record.get("start_reason") != "cut":
        problems.append(f"start_reason {record.get('start_reason')!r}, not cut")
    if record.get("previous") != previous:
        problems.append(f"previous {record.get('previous')!r}, not {previous}")
    if missing_in_order(events, [("flight_opened", {"reason": "cut", "previous": previous})]):
        problems.append("its timeline has no flight_opened (cut) naming the previous flight")
    return problems


def staged_px4_logs(record: dict[str, Any], flight_dir: Path) -> list[str]:
    """The PX4 logs the record says are staged and whose file is complete in px4/."""
    staged = []
    for entry in record.get("px4_logs") or []:
        if not isinstance(entry, dict) or entry.get("state") != "staged":
            continue
        path = flight_dir / "px4" / str(entry.get("file"))
        if path.is_file() and (entry.get("size") in (None, path.stat().st_size)):
            staged.append(str(entry.get("file")))
    return staged


def entity_directory_name(entity_id: str) -> str:
    """The logs/ folder of a node (as the daemon names it)."""
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", entity_id or "")
    return "entity" if name in ("", ".", "..") else name


def missing_output_logs(flight_dir: Path, entities: Iterable[str]) -> list[str]:
    return sorted(e for e in entities
                  if not (flight_dir / "logs" / entity_directory_name(e) / "output.log").is_file())


def running_entities(runtime_status: dict[str, Any]) -> list[str]:
    """The daemon's managed nodes that are up, from its runtime status."""
    nodes = runtime_status.get("managed_nodes")
    if isinstance(nodes, dict) and nodes:
        return sorted(key for key, state in nodes.items() if state == "active")
    processes = runtime_status.get("processes") or {}
    return sorted(key for key, state in processes.items() if isinstance(state, dict) and state.get("alive"))


def flight_directory(root: Path, profile: str, flight_id: str) -> Path:
    """``<root>/<profile>/<UTC date>/<id>`` (also accepts a profile root)."""
    for base in (root / profile, root):
        candidate = base / flight_id[:10] / flight_id
        if candidate.is_dir():
            return candidate
    return root / profile / flight_id[:10] / flight_id


# ------------------------------------------------------------------ runtime


@dataclass
class Report:
    results: list[tuple[str, str, str]] = field(default_factory=list)

    def check(self, label: str, ok: bool, detail: str = "") -> bool:
        self._add("PASS" if ok else "FAIL", label, detail)
        return ok

    def skip(self, label: str, note: str) -> None:
        self._add("SKIP", label, note)

    def _add(self, verdict: str, label: str, detail: str) -> None:
        self.results.append((verdict, label, detail))
        print(f"{verdict} {label}" + (f": {detail}" if detail else ""), flush=True)

    @property
    def failed(self) -> list[str]:
        return [label for verdict, label, _ in self.results if verdict == "FAIL"]


class StatusWatch:
    """Polls the Runtime API's flight data status in the background."""

    def __init__(self, url: str | None, period_s: float = 0.2):
        self.url = url
        self.period_s = period_s
        self.samples: list[tuple[float, dict[str, Any]]] = []
        self.last_error = ""
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> "StatusWatch":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5.0)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                state = flight_layout.fetch_status(self.url, timeout_sec=2.0)
                with self._lock:
                    self.samples.append((time.time(), state))
                    del self.samples[:-20000]
            except RuntimeError as exc:
                self.last_error = str(exc)
            self._stop.wait(self.period_s)

    def latest(self) -> dict[str, Any]:
        with self._lock:
            return dict(self.samples[-1][1]) if self.samples else {}

    def since(self, moment: float) -> list[dict[str, Any]]:
        with self._lock:
            return [state for when, state in self.samples if when >= moment]

    def flight_id(self) -> str | None:
        return (self.latest().get("flight") or {}).get("id")


def wait_until(predicate: Callable[[], Any], timeout: float, step: float = 0.25, spin: Callable[[float], None] | None = None) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value or time.monotonic() >= deadline:
            return value
        (spin or time.sleep)(step)


def iii(*args: str, timeout: float = 300.0) -> subprocess.CompletedProcess[str]:
    executable = shutil.which("iii") or str(ROOT / "tools" / "III-Drone-CLI" / "bin" / "iii")
    return subprocess.run([executable, *args, "--confirm", "--non-interactive"],
                          capture_output=True, text=True, timeout=timeout, check=False)


def daemon_runtime_status() -> dict[str, Any]:
    try:
        from iii_drone_runtime.daemon.client import DaemonClient

        return DaemonClient().runtime_status()
    except Exception as exc:  # noqa: BLE001 - reported as a note, the check goes on
        print(f"  note: the daemon's runtime status is unavailable: {exc}", flush=True)
        return {}


def make_pilot():
    """The ROS node that flies the vehicle (imports ROS only when flying)."""
    import rclpy
    from rclpy.node import Node
    from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
    from px4_msgs.msg import VehicleCommand, VehicleStatus
    from iii_drone_interfaces.msg import MissionModeStatus

    class Pilot(Node):
        Command = VehicleCommand
        AUTO_MISSION = VehicleStatus.NAVIGATION_STATE_AUTO_MISSION
        AUTO_LOITER = VehicleStatus.NAVIGATION_STATE_AUTO_LOITER
        AUTO_TAKEOFF = VehicleStatus.NAVIGATION_STATE_AUTO_TAKEOFF

        def __init__(self) -> None:
            super().__init__("check_flight_recorder_sim")
            px4_qos = QoSProfile(reliability=ReliabilityPolicy.BEST_EFFORT, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                                 history=HistoryPolicy.KEEP_LAST, depth=1)
            mission_qos = QoSProfile(reliability=ReliabilityPolicy.RELIABLE, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                                     history=HistoryPolicy.KEEP_LAST, depth=1)
            self.status: Any = None
            self.mission: Any = None
            self.create_subscription(VehicleStatus, "/fmu/out/vehicle_status_v1", self._on_status, px4_qos)
            self.create_subscription(MissionModeStatus, "/mission/status", self._on_mission, mission_qos)
            self.publisher = self.create_publisher(VehicleCommand, "/fmu/in/vehicle_command", 10)

        def _on_status(self, message: Any) -> None:
            self.status = message

        def _on_mission(self, message: Any) -> None:
            self.mission = message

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

        def arm(self, value: bool) -> None:
            self.command(VehicleCommand.VEHICLE_CMD_COMPONENT_ARM_DISARM, 1.0 if value else 0.0)

        def nav_state(self, nav_state: int) -> None:
            self.command(VehicleCommand.VEHICLE_CMD_SET_NAV_STATE, nav_state)

        def spin(self, seconds: float) -> None:
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                rclpy.spin_once(self, timeout_sec=min(0.05, max(0.0, deadline - time.monotonic())))

        def armed(self) -> bool:
            return self.status is not None and self.status.arming_state == VehicleStatus.ARMING_STATE_ARMED

        def in_nav_state(self, nav_state: int) -> bool:
            return self.status is not None and self.status.nav_state == nav_state

        def mission_active(self) -> bool:
            return self.mission is not None and bool(self.mission.mission_active)

        def mission_id(self) -> str:
            return str(self.mission.active_catalog_id) if self.mission is not None else ""

        def wait(self, predicate: Callable[[], Any], timeout: float) -> Any:
            return wait_until(predicate, timeout, step=0.05, spin=self.spin)

    rclpy.init()
    return Pilot(), rclpy.shutdown


# ------------------------------------------------------------------- checks


class FlightRecorderCheck:
    def __init__(self, args: argparse.Namespace, pilot: Any, watch: StatusWatch, state: dict[str, Any]):
        self.args = args
        self.pilot = pilot
        self.watch = watch
        self.report = Report()
        self.root = Path(str(state.get("root") or flight_layout.default_root()))
        self.profile = str(state.get("profile") or "sim")
        self.auto_stop = bool((state.get("auto_stop") or {}).get("enabled"))
        self.iii_stopped = False
        self.cut_at: dict[str, float] = {}  # flight id -> when its disarm was seen

    # -- helpers

    def flight_dir(self, flight_id: str) -> Path:
        return flight_directory(self.root, self.profile, flight_id)

    def record(self, flight_id: str) -> dict[str, Any]:
        return flight_layout.read_record(self.flight_dir(flight_id))

    def timeline(self, flight_id: str) -> list[dict[str, Any]]:
        return flight_layout.read_timeline(self.flight_dir(flight_id))

    def wait_timeline(self, flight_id: str, expected: list[Any], timeout: float = 10.0) -> list[str]:
        wait_until(lambda: not missing_in_order(self.timeline(flight_id), expected), timeout, spin=self.pilot.spin)
        return missing_in_order(self.timeline(flight_id), expected)

    def wait_cut(self, old_id: str, timeout: float = 20.0) -> str | None:
        new_id = wait_until(lambda: (self.watch.flight_id() or old_id) != old_id and self.watch.flight_id(),
                            timeout, spin=self.pilot.spin)
        # The record is rewritten right after the status changes.
        wait_until(lambda: self.record(old_id).get("ended_at"), 10.0, spin=self.pilot.spin)
        return new_id or None

    def wait_download_idle(self, timeout: float) -> bool:
        return bool(wait_until(lambda: not (self.watch.latest().get("px4_log") or {}).get("blocking"),
                               timeout, step=0.5, spin=self.pilot.spin))

    def disarmed_and_cut(self, label: str, old_id: str, *, flown: bool, takeoffs: int | None,
                         mission_id: str | None) -> str | None:
        self.cut_at[old_id] = time.time()
        new_id = self.wait_cut(old_id)
        if not self.report.check(f"{label} cut once disarmed", bool(new_id),
                                 f"{old_id} -> {new_id}" if new_id else f"{old_id} still open 20 s after the disarm"):
            return None
        problems = closed_record_problems(self.record(old_id), flown=flown, takeoffs=takeoffs, mission_id=mission_id)
        self.report.check(f"{label} closed record", not problems, "; ".join(problems) or
                          f"end_reason cut, flown {flown}" + (f", missions has {mission_id}" if mission_id else ""))
        wait_until(lambda: not opened_at_cut_problems(self.record(new_id), self.timeline(new_id), old_id),
                   10.0, spin=self.pilot.spin)
        problems = opened_at_cut_problems(self.record(new_id), self.timeline(new_id), old_id)
        if self.record(old_id).get("next") not in (None, new_id):
            problems.append(f"{old_id} next is {self.record(old_id).get('next')!r}")
        self.report.check(f"{label} new flight opened at the cut", not problems,
                          "; ".join(problems) or f"{new_id}, previous {old_id}")
        self._after_cut(label, old_id, new_id)
        return new_id

    def _after_cut(self, label: str, old_id: str, new_id: str) -> None:
        if self.auto_stop:
            found = wait_until(lambda: any(e.get("event") == "auto_stop"
                                           for e in self.timeline(old_id) + self.timeline(new_id)),
                               30.0, spin=self.pilot.spin)
            self.report.check(f"{label} auto stop at the cut", bool(found),
                              "auto_stop on the timeline" if found else "no auto_stop event within 30 s")
            self.iii_stopped = True
        elif not self.iii_stopped:
            result = iii("system", "stop", timeout=120.0)
            self.iii_stopped = result.returncode == 0
            print(f"  III stopped after the cut (auto stop is off): exit {result.returncode}", flush=True)

    def ensure_iii_started(self) -> bool:
        if not self.iii_stopped:
            return True
        if not self.wait_download_idle(self.args.px4_log_timeout):
            print("  note: a PX4 log still downloads; iii system start will wait for it", flush=True)
        self.pilot.mission = None  # wait for the restarted executor's own status
        result = iii("system", "start", timeout=360.0)
        print(f"  iii system start: exit {result.returncode}", flush=True)
        self.iii_stopped = result.returncode != 0
        return result.returncode == 0

    def take_off(self) -> bool:
        p = self.pilot
        p.arm(True)
        if not p.wait(p.armed, 10):
            return False
        p.command(p.Command.VEHICLE_CMD_NAV_TAKEOFF)
        return bool(p.wait(lambda: p.in_nav_state(p.AUTO_TAKEOFF), 10)
                    and p.wait(lambda: p.in_nav_state(p.AUTO_LOITER), 60))

    def land(self) -> bool:
        p = self.pilot
        p.command(p.Command.VEHICLE_CMD_NAV_LAND)
        return bool(p.wait(lambda: not p.armed(), 120))

    # -- the checks

    def run(self) -> None:
        flight_id = self.check_open_from_boot()
        if flight_id is None:
            return
        entities = running_entities(daemon_runtime_status())
        mission_id = self.pilot.mission_id()
        old_id = self.check_mission_flight(flight_id, mission_id)
        if old_id is None:
            return
        self.check_recording(old_id, entities)
        self.check_px4_log(old_id)
        self.check_ground_only()
        self.check_mission_disarm()
        if not self.args.leave_stopped:
            self.ensure_iii_started()

    def check_open_from_boot(self) -> str | None:
        print("(a) A flight is open from boot", flush=True)
        flight_id = wait_until(self.watch.flight_id, 5.0, spin=self.pilot.spin)
        if not self.report.check("(a) flight open", bool(flight_id), str(flight_id or "no open flight in the status")):
            return None
        record, events = self.record(flight_id), self.timeline(flight_id)
        opened = events[0] if events else {}
        problems = []
        if not record:
            problems.append(f"no flight.yaml in {self.flight_dir(flight_id)}")
        if record.get("ended_at"):
            problems.append("its record has an end")
        if opened.get("event") != "flight_opened" or opened.get("reason") not in FLIGHT_OPEN_REASONS:
            problems.append(f"the timeline starts with {opened or 'nothing'}, not flight_opened")
        self.report.check("(a) record and timeline", not problems, "; ".join(problems)
                          or f"{self.flight_dir(flight_id)}, opened by {opened.get('reason')}")
        return flight_id

    def check_mission_flight(self, flight_id: str, mission_id: str) -> str | None:
        p = self.pilot
        print("(b) Arming alone", flush=True)
        p.arm(True)
        if not self.report.check("(b) armed", bool(p.wait(p.armed, 10)), "PX4 armed"):
            return None
        p.spin(3.0)
        missing = self.wait_timeline(flight_id, ["armed"])
        self.report.check("(b) same flight", self.watch.flight_id() == flight_id and not missing,
                          f"still {self.watch.flight_id()}" + (f"; timeline lacks {missing}" if missing else ""))

        print(f"(c) Take off, mission {mission_id}, Hold, land", flush=True)
        p.command(p.Command.VEHICLE_CMD_NAV_TAKEOFF)
        airborne = p.wait(lambda: p.in_nav_state(p.AUTO_TAKEOFF), 10) and p.wait(lambda: p.in_nav_state(p.AUTO_LOITER), 60)
        self.report.check("(c) takeoff", bool(airborne), "in Hold after PX4's takeoff")
        p.nav_state(p.AUTO_MISSION)
        started = self.report.check("(c) mission started", bool(p.wait(p.mission_active, 15)),
                                    f"{p.mission_id()} active")
        p.spin(5.0)
        p.nav_state(p.AUTO_LOITER)
        if started:
            self.report.check("(c) Hold ends the mission", bool(p.wait(lambda: not p.mission_active(), 20)), "")
        if not self.report.check("(c) landed and disarmed", self.land(), ""):
            return None
        expected = ["armed", "takeoff", ("mission_started", {"mission_id": mission_id}), "mission_ended",
                    "landed", "disarmed", "flight_closed"]
        new_id = self.disarmed_and_cut("(c)", flight_id, flown=True, takeoffs=1, mission_id=mission_id)
        missing = self.wait_timeline(flight_id, expected)
        self.report.check("(c) timeline", not missing, f"lacks {missing}" if missing else "armed .. flight_closed in order")
        return flight_id if new_id else None

    def check_recording(self, flight_id: str, entities: list[str]) -> None:
        print("(d) The flight's bag and node logs", flush=True)
        directory = self.flight_dir(flight_id)
        bag = directory / "rosbag"
        finished = wait_until(lambda: (bag / "metadata.yaml").is_file(), 30.0, spin=self.pilot.spin)
        mcaps = sorted(bag.glob("*.mcap")) if bag.is_dir() else []
        self.report.check("(d) rosbag", bool(finished and mcaps),
                          f"metadata.yaml and {len(mcaps)} mcap file(s)" if finished and mcaps
                          else f"{bag}: metadata.yaml {'present' if finished else 'missing'}, {len(mcaps)} mcap")
        logged = flight_layout.log_entities(directory)
        missing = missing_output_logs(directory, entities)
        from_boot = self.record(flight_id).get("start_reason") in ("iii_boot", "daemon_start")
        if missing and not from_boot:
            # A quiet node writes nothing in a flight that began at a cut.
            print(f"  note: no output.log for {missing} (the flight began at a cut)", flush=True)
            missing = []
        self.report.check("(d) node logs", bool(logged) and not missing,
                          f"missing logs/<node>/output.log for {missing}" if missing
                          else f"{len(logged)} node log(s) for {len(entities)} running node(s)")

    def check_px4_log(self, flight_id: str) -> None:
        print(f"(e) PX4's log staged within {self.args.px4_log_timeout:.0f} s", flush=True)
        cut_at = self.cut_at.get(flight_id, time.time())
        directory = self.flight_dir(flight_id)
        left = max(5.0, self.args.px4_log_timeout - (time.time() - cut_at))
        staged = wait_until(lambda: staged_px4_logs(self.record(flight_id), directory),
                            left, step=1.0, spin=self.pilot.spin)
        self.report.check("(e) PX4 log staged", bool(staged),
                          f"{staged} in {directory / 'px4'}" if staged else f"none within {self.args.px4_log_timeout:.0f} s")
        # The daemon may see the disarm (and start the download) before this
        # check does; a log that blocks belongs to a cut, so a margin is safe.
        samples = self.watch.since(cut_at - 10.0)
        blocking = [s.get("px4_log") for s in samples if (s.get("px4_log") or {}).get("blocking")]
        self.report.check("(e) download reported as blocking", bool(blocking),
                          f"{len(blocking)} status sample(s) with px4_log.blocking" if blocking
                          else "px4_log.blocking was never true while polling every "
                               f"{self.watch.period_s:.1f} s" + (f" ({self.watch.last_error})" if self.watch.last_error else ""))
        self.wait_download_idle(self.args.px4_log_timeout)

    def check_ground_only(self) -> None:
        p = self.pilot
        print("(g) Arm and disarm without a takeoff", flush=True)
        # The cut of (c) stopped III (the uXRCE-DDS agent too): the pilot's
        # commands over ROS reach PX4 only once it is started again.
        if not self.ensure_iii_started():
            self.report.check("(g) armed", False, "III did not start again after the cut")
            return
        flight_id = self.watch.flight_id()
        p.arm(True)
        if not self.report.check("(g) armed", bool(p.wait(p.armed, 10)), ""):
            return
        p.spin(3.0)
        p.arm(False)
        if not self.report.check("(g) disarmed", bool(p.wait(lambda: not p.armed(), 10)), ""):
            return
        self.disarmed_and_cut("(g)", flight_id, flown=False, takeoffs=0, mission_id=None)
        events = self.timeline(flight_id)
        problems = missing_in_order(events, ["armed", "disarmed", "flight_closed"])
        if any(e.get("event") == "takeoff" for e in events):
            problems.append("a takeoff event")
        self.report.check("(g) timeline", not problems, f"{problems}" if problems else "armed, disarmed, flight_closed")
        self.wait_download_idle(self.args.px4_log_timeout)

    def check_mission_disarm(self) -> None:
        p = self.pilot
        label = "(f) disarm during a mission does not cut"
        if self.args.mission_disarm_timeout <= 0:
            self.report.skip(label, "the selected mission must land and disarm mid-mission in SIM (e.g. on the "
                                    "line); pass --mission-disarm-timeout SEC for such a mission")
            return
        print("(f) Disarm while the mission is active", flush=True)
        if not self.ensure_iii_started() or not p.wait(lambda: p.mission_id() and not p.mission_active(), 120):
            self.report.check(label, False, "III or the mission executor did not come back")
            return
        flight_id = self.watch.flight_id()
        if not self.take_off():
            self.report.check(label, False, "takeoff failed")
            return
        p.nav_state(p.AUTO_MISSION)
        if not p.wait(p.mission_active, 15):
            self.report.check(label, False, "the mission did not start")
            self.land()
            return
        p.wait(lambda: not p.armed() or not p.mission_active(), self.args.mission_disarm_timeout)
        if p.armed() or not p.mission_active():
            self.report.skip(label, f"{p.mission_id()} did not disarm mid-mission within "
                                    f"{self.args.mission_disarm_timeout:.0f} s")
            p.nav_state(p.AUTO_LOITER)
            p.wait(lambda: not p.mission_active(), 20)
            if self.land():
                self.disarmed_and_cut("(f) cleanup", flight_id, flown=True, takeoffs=None, mission_id=None)
            return
        p.spin(5.0)
        held = self.watch.flight_id() == flight_id
        hold = (self.watch.latest().get("flight") or {}).get("cut_hold")
        self.report.check(label, held, f"{flight_id} still open, held by {hold}" if held
                          else f"cut to {self.watch.flight_id()}")
        # The cut comes once the hold ends: the mission ends, landed and disarmed.
        p.wait(lambda: not p.mission_active(), self.args.mission_disarm_timeout)
        if p.armed():
            p.nav_state(p.AUTO_LOITER)
            self.land()
        if held:
            self.disarmed_and_cut("(f)", flight_id, flown=True, takeoffs=None, mission_id=p.mission_id() or None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--runtime-api", default=None, help="Runtime API URL (default: III_RUNTIME_API_URL or 127.0.0.1:8765)")
    parser.add_argument("--px4-log-timeout", type=float, default=120.0)
    parser.add_argument("--mission-disarm-timeout", type=float, default=0.0,
                        help="seconds to wait for the selected mission to disarm mid-mission, and then to end; 0 skips (f)")
    parser.add_argument("--leave-stopped", action="store_true", help="do not start III again at the end")
    args = parser.parse_args(argv)

    try:
        state = flight_layout.fetch_status(args.runtime_api, timeout_sec=5.0)
    except RuntimeError as exc:
        print(f"PRECONDITION: the flight data status is unavailable: {exc}", flush=True)
        return 2
    pilot, shutdown = make_pilot()
    watch = StatusWatch(args.runtime_api).start()
    try:
        if not pilot.wait(lambda: pilot.status is not None, 20):
            print("PRECONDITION: no PX4 vehicle status; is PX4 SITL connected?", flush=True)
            return 2
        if pilot.armed():
            print("PRECONDITION: the vehicle must be landed and disarmed", flush=True)
            return 2
        if not pilot.wait(lambda: pilot.mission_id(), 10) or pilot.mission_active():
            print("PRECONDITION: select a mission (none selected, or one is active)", flush=True)
            return 2
        check = FlightRecorderCheck(args, pilot, watch, state)
        print(f"Flights in {check.root / check.profile}; mission {pilot.mission_id()}; "
              f"auto stop {'on' if check.auto_stop else 'off (the check stops III after the cut)'}", flush=True)
        check.run()
    finally:
        watch.stop()
        pilot.destroy_node()
        shutdown()
    failed = check.report.failed
    print(f"RESULT: FAILED ({len(failed)} check(s))" if failed else "RESULT: PASSED", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
