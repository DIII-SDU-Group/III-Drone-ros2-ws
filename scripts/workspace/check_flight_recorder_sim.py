#!/usr/bin/env python3
"""SIM check: one flight record per flight, PX4 logs on demand (docs/flight-data.md).

Run inside the devcontainer from the workspace root, with a SIM stack booted
and started (PX4 SITL with the III runtime, ``iii system boot`` and ``iii
system start``), the vehicle landed and disarmed, and a mission selected in
the mission catalog::

    python3 scripts/workspace/check_flight_recorder_sim.py [--mission-disarm-timeout SEC]

It flies the simulated vehicle like a pilot, over ROS 2 (uXRCE-DDS,
``/fmu/in/vehicle_command``), reads the daemon's flight data state from the
Runtime API (``GET /cli/flight-data/status``) and the flights on disk, and
runs ``iii flight-data pull``. III is never stopped or restarted:

(a) a flight is open from boot: flight.yaml, timeline flight_opened;
(b) arming alone keeps the same flight;
(c) takeoff, the selected mission (PX4 Mission = III Mission), Hold, land,
    disarm: the flight is cut once disarmed with no mission; its record says
    cut, flown, 1 takeoff, the mission; its timeline has armed, takeoff,
    mission_started/ended, landed, disarmed, flight_closed; a new flight
    opened at the cut (start_reason cut, previous = the old flight); III keeps
    running (the mission executor still reports);
(d) the old flight's rosbag/ has metadata.yaml and mcap files, and
    logs/<node>/output.log exists for the running nodes;
(e) PX4's log of the flight is listed in its record as on_px4 after the cut,
    and nothing was downloaded;
(g) a second flown flight right after, without restarting III: cut, its PX4
    log listed as on_px4;
(h) arming and disarming without a takeoff cuts a flight marked not flown;
(i) ``iii flight-data pull --latest`` downloads the newest flown flight's PX4
    log and its report ends OK; the log is pulled in the record and on disk;
(j) while the daemon downloads a PX4 log (flight (c)'s, requested through the
    Runtime API) PX4 refuses to arm (III's PX4 arming check); SKIP when the
    log downloaded before an arming attempt could be made;
(k) ``iii flight-data pull`` while armed is refused and pulls nothing;
(l) ``iii flight-data pull --all --since <check start>`` downloads every
    remaining PX4 log of this run's flights and reports OK;
(f) a disarm while the mission is active does not cut (needs a mission that
    lands and disarms mid-mission in SIM, e.g. on the line: pass
    --mission-disarm-timeout; skipped otherwise).

Prints PASS, FAIL or SKIP per check and a RESULT line; exit status 0 when
nothing failed, 1 on a failed check, 2 when a precondition is not met. It
flies the simulated vehicle only.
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


def pulled_px4_logs(record: dict[str, Any], flight_dir: Path) -> list[str]:
    """The PX4 logs the record says are pulled and whose file is complete in px4/."""
    pulled = []
    for entry in record.get("px4_logs") or []:
        if not isinstance(entry, dict) or entry.get("state") not in ("pulled", "staged"):
            continue
        path = flight_dir / "px4" / str(entry.get("file"))
        if path.is_file() and (entry.get("size") in (None, path.stat().st_size)):
            pulled.append(str(entry.get("file")))
    return pulled


def on_px4_logs(record: dict[str, Any]) -> list[str]:
    """The PX4 logs the record lists as still on PX4."""
    return [str(entry.get("file")) for entry in record.get("px4_logs") or []
            if isinstance(entry, dict) and entry.get("state") in ("on_px4", "pending")]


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
    """Run a read-only ``iii`` command (``flight-data pull``) without prompts.

    The CLI refuses operation controls (``--confirm``) on a read-only
    command with a usage error, so only ``--non-interactive`` is passed.
    """
    executable = shutil.which("iii") or str(ROOT / "tools" / "III-Drone-CLI" / "bin" / "iii")
    return subprocess.run([executable, *args, "--non-interactive"],
                          capture_output=True, text=True, timeout=timeout, check=False)


def result_line(output: str) -> str:
    """The CLI's closing 'Result: ...' line."""
    return next((line.strip() for line in reversed(output.splitlines()) if line.strip().startswith("Result:")), "")


def request_px4_download(url: str | None, flights: list[str]) -> dict[str, Any]:
    """POST /cli/flight-data/px4-download (what 'iii flight-data pull' asks)."""
    import json
    import os
    from urllib.request import Request, urlopen

    base = (url or os.environ.get("III_RUNTIME_API_URL") or "http://127.0.0.1:8765").rstrip("/")
    request = Request(f"{base}/cli/flight-data/px4-download", data=json.dumps({"flights": flights}).encode(),
                      headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(request, timeout=10.0) as response:
        return json.loads(response.read().decode("utf-8"))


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
        self.cut_at: dict[str, float] = {}  # flight id -> when its disarm was seen
        self.started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 5))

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
        # III keeps running after a flight: the mission executor still reports.
        self.pilot.mission = None
        alive = self.pilot.wait(lambda: self.pilot.mission is not None, 10)
        self.report.check(f"{label} III keeps running", bool(alive),
                          "the mission executor still publishes /mission/status" if alive
                          else "no /mission/status within 10 s of the cut")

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
        first = self.check_mission_flight(flight_id, mission_id)
        if first is None:
            return
        self.check_recording(first, entities)
        self.check_px4_listed("(e)", first)
        second = self.check_second_flight()
        self.check_ground_only()
        if second is not None:
            self.check_pull_latest(second)
        self.check_arming_refused(first)
        self.check_pull_refused_while_armed()
        self.check_pull_all()
        self.check_mission_disarm()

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

    def check_second_flight(self) -> str | None:
        print("(g) A second flight right after, without restarting III", flush=True)
        flight_id = self.watch.flight_id()
        if not self.report.check("(g) takeoff", self.take_off(), "in Hold after PX4's takeoff"):
            return None
        self.pilot.spin(5.0)
        if not self.report.check("(g) landed and disarmed", self.land(), ""):
            return None
        new_id = self.disarmed_and_cut("(g)", flight_id, flown=True, takeoffs=1, mission_id=None)
        if new_id is None:
            return None
        self.check_px4_listed("(g)", flight_id)
        return flight_id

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

    def check_px4_listed(self, label: str, flight_id: str) -> None:
        print(f"{label} PX4's log listed as on PX4, nothing downloaded", flush=True)
        listed = wait_until(lambda: on_px4_logs(self.record(flight_id)), 60.0, step=1.0, spin=self.pilot.spin)
        self.report.check(f"{label} PX4 log on PX4", bool(listed),
                          f"{listed} listed in flight.yaml" if listed else "no on_px4 entry within 60 s of the cut")
        downloaded = sorted((self.flight_dir(flight_id) / "px4").glob("*.ulg*"))
        downloading = [s for s in self.watch.since(self.cut_at.get(flight_id, time.time()))
                       if (s.get("px4_log") or {}).get("state") == "downloading"]
        self.report.check(f"{label} no download at the cut", not downloaded and not downloading,
                          "px4/ empty, never downloading" if not downloaded and not downloading
                          else f"{[p.name for p in downloaded]} in px4/, {len(downloading)} downloading sample(s)")

    def check_pull_latest(self, flight_id: str) -> None:
        print("(i) iii flight-data pull --latest", flush=True)
        since = time.time()
        result = iii("flight-data", "pull", "--latest", timeout=900.0)
        output = result.stdout + result.stderr
        self.report.check("(i) pull --latest OK", result.returncode == 0 and result_line(output).startswith("Result: OK")
                          and "WARN " not in output,
                          f"exit {result.returncode}; {result_line(output) or output.strip()[-300:]}")
        pulled = pulled_px4_logs(self.record(flight_id), self.flight_dir(flight_id))
        self.report.check("(i) PX4 log pulled", bool(pulled) and not on_px4_logs(self.record(flight_id)),
                          f"{pulled} in {self.flight_dir(flight_id) / 'px4'}" if pulled else "nothing pulled")
        held = [s for s in self.watch.since(since) if (s.get("px4_log") or {}).get("blocking")]
        self.report.check("(i) arming refused while it downloaded", bool(held),
                          f"{len(held)} status sample(s) with px4_log.blocking" if held
                          else "px4_log.blocking was never seen (the download may have been shorter than the poll)")

    def check_arming_refused(self, flight_id: str) -> None:
        p = self.pilot
        label = "(j) arming refused while a PX4 log downloads"
        print(label, flush=True)
        if not on_px4_logs(self.record(flight_id)):
            self.report.skip(label, f"flight {flight_id} has no log left on PX4")
            return
        try:
            reply = request_px4_download(self.args.runtime_api, [flight_id])
        except Exception as exc:  # noqa: BLE001
            self.report.check(label, False, f"the download request failed: {exc}")
            return
        if not self.report.check("(j) download accepted", bool(reply.get("ok")), str(reply)[:300]):
            return
        downloading = wait_until(lambda: (self.watch.latest().get("px4_log") or {}).get("state") == "downloading",
                                 30.0, step=0.05, spin=self.pilot.spin)
        if not downloading:
            self.report.skip(label, "the log downloaded before an arming attempt could be made")
            return
        lock = (self.watch.latest().get("px4_log") or {}).get("arming_lock") or {}
        self.report.check("(j) arming check confirmed", bool(lock.get("acknowledged")), str(lock))
        p.arm(True)
        armed = p.wait(p.armed, 5)
        if armed:
            p.arm(False)
            p.wait(lambda: not p.armed(), 10)
        still = (self.watch.latest().get("px4_log") or {}).get("blocking")
        self.report.check(label, not armed, "PX4 refused to arm" + ("" if still else " (the download had ended)")
                          if not armed else "PX4 ARMED during the download")
        wait_until(lambda: ((self.watch.latest().get("px4_log") or {}).get("request") or {}).get("state")
                   in ("done", "failed"), self.args.px4_log_timeout, step=0.5, spin=self.pilot.spin)
        request = (self.watch.latest().get("px4_log") or {}).get("request") or {}
        self.report.check("(j) download done", request.get("state") == "done", str(request.get("detail")))
        if armed:  # the arm cancelled it: the flight data now has a cut to clean up
            self.wait_cut(self.watch.flight_id() or "")

    def check_pull_refused_while_armed(self) -> None:
        p = self.pilot
        label = "(k) pull refused while armed"
        print(label, flush=True)
        flight_id = self.watch.flight_id()
        p.arm(True)
        if not p.wait(p.armed, 10):
            self.report.check(label, False, "could not arm")
            return
        result = iii("flight-data", "pull", "--all", "--since", self.started_at, timeout=120.0)
        output = result.stdout + result.stderr
        p.arm(False)
        p.wait(lambda: not p.armed(), 10)
        refused = result.returncode == 20 and "armed" in output
        self.report.check(label, refused, f"exit {result.returncode}; {result_line(output)}")
        if flight_id:
            self.disarmed_and_cut("(k)", flight_id, flown=False, takeoffs=0, mission_id=None)

    def check_pull_all(self) -> None:
        print("(l) iii flight-data pull --all (this run's flights)", flush=True)
        result = iii("flight-data", "pull", "--all", "--since", self.started_at, timeout=1800.0)
        output = result.stdout + result.stderr
        print("\n".join("  " + line for line in output.splitlines() if line.strip().startswith(("rosbag", "III logs",
                                                                                                  "PX4 log", "20"))),
              flush=True)
        self.report.check("(l) pull --all OK", result.returncode == 0 and result_line(output).startswith("Result: OK"),
                          f"exit {result.returncode}; {result_line(output)}")
        first_id = self.started_at.replace(":", "-").replace("T", "_")
        left = [row["id"] for row in flight_layout.list_flights(self.root, self.profile)
                if row["id"] >= first_id and row["id"] != self.watch.flight_id()
                and on_px4_logs(self.record(row["id"]))]
        self.report.check("(l) nothing left on PX4", not left, f"still on PX4: {left}" if left else "")

    def check_ground_only(self) -> None:
        p = self.pilot
        print("(h) Arm and disarm without a takeoff", flush=True)
        flight_id = self.watch.flight_id()
        p.arm(True)
        if not self.report.check("(h) armed", bool(p.wait(p.armed, 10)), ""):
            return
        p.spin(3.0)
        p.arm(False)
        if not self.report.check("(h) disarmed", bool(p.wait(lambda: not p.armed(), 10)), ""):
            return
        self.disarmed_and_cut("(h)", flight_id, flown=False, takeoffs=0, mission_id=None)
        events = self.timeline(flight_id)
        problems = missing_in_order(events, ["armed", "disarmed", "flight_closed"])
        if any(e.get("event") == "takeoff" for e in events):
            problems.append("a takeoff event")
        self.report.check("(h) timeline", not problems, f"{problems}" if problems else "armed, disarmed, flight_closed")

    def check_mission_disarm(self) -> None:
        p = self.pilot
        label = "(f) disarm during a mission does not cut"
        if self.args.mission_disarm_timeout <= 0:
            self.report.skip(label, "the selected mission must land and disarm mid-mission in SIM (e.g. on the "
                                    "line); pass --mission-disarm-timeout SEC for such a mission")
            return
        print("(f) Disarm while the mission is active", flush=True)
        if not p.wait(lambda: p.mission_id() and not p.mission_active(), 120):
            self.report.check(label, False, "the mission executor is not ready")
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
    parser.add_argument("--px4-log-timeout", type=float, default=300.0,
                        help="seconds a PX4 log download may take")
    parser.add_argument("--mission-disarm-timeout", type=float, default=0.0,
                        help="seconds to wait for the selected mission to disarm mid-mission, and then to end; 0 skips (f)")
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
        print(f"Flights in {check.root / check.profile}; mission {pilot.mission_id()}", flush=True)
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
