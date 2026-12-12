"""Flight records on this host and the system daemon's flight data state.

One record per flight (docs/flight-data.md): a flight runs from III boot, or
the previous cut, to the next cut (disarmed with nothing holding the flight
open). The system daemon writes each flight to::

    <root>/<profile>/<UTC date>/<UTC start>Z/
        flight.yaml       the record, rewritten atomically
        timeline.jsonl    append-only events, one JSON object per line
        rosbag/           metadata.yaml, *.mcap
        px4/<start>Z.ulg  the PX4 log(s) that end in this flight
        logs/<node>/output.log, logs/journal/<unit>.log
    <root>/<profile>/unknown/px4/   PX4 logs no flight claims

``root`` is ``III_FLIGHT_DATA_ROOT``, else this workspace's ``flight-data/``,
else ``/home/iii/ws/flight-data``. The flight id is the folder name
(``YYYY-MM-DD_HH-MM-SSZ``, ``_2``, ``_3`` on a clash).

API (ROS-free, shared by the MCP tools, the scenario suite, SIM checks and
tests):

- ``default_root() -> Path``
- ``list_flights(root, profile=None) -> list[dict]``: every flight, oldest
  first; a row per flight (see ``flight_row``) with ``open`` set on the newest
  flight of a profile that has no end, ``cut_off`` on an older one without.
- ``select_flights(rows, since=, until=, flown_only=, mission_id=)``: flights
  that overlap the UTC window [since, until].
- ``find_flight(rows, name)``: by id, ``<profile>/<date>/<id>``, ``latest``
  (newest flown) or ``open``.
- ``read_record(flight_dir)``, ``read_timeline(flight_dir)``,
  ``segments(record, events)``.
- ``fetch_status(url=None, timeout_sec=5.0)``: the Runtime API's
  ``GET /cli/flight-data/status`` (sessionless).
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from typing import Any, Iterable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import yaml


DEFAULT_FLIGHT_DATA_ROOT = Path("/home/iii/ws/flight-data")
FLIGHT_FILE = "flight.yaml"
TIMELINE_FILE = "timeline.jsonl"
ROSBAG_DIRECTORY = "rosbag"
PX4_DIRECTORY = "px4"
LOGS_DIRECTORY = "logs"
STATUS_PATH = "/cli/flight-data/status"

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_FLIGHT_ID = re.compile(r"^(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})Z(?:_(\d+))?$")


# ------------------------------------------------------------------ time


def parse_utc(value: Any) -> datetime | None:
    """An ISO 8601 time or a flight id as an aware UTC datetime."""
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value or "").strip()
    if not text:
        return None
    match = _FLIGHT_ID.match(text)
    if match:
        return datetime.strptime(match.group(1), "%Y-%m-%d_%H-%M-%S").replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _flight_order(flight_id: str) -> tuple[str, int]:
    """Start, then clash suffix: ``..Z`` < ``..Z_2`` < ``..Z_10``."""
    match = _FLIGHT_ID.match(flight_id)
    if not match:
        return (flight_id, 0)
    return (match.group(1), int(match.group(2)) if match.group(2) else 1)


# ----------------------------------------------------------------- the tree


def default_root() -> Path:
    configured = os.environ.get("III_FLIGHT_DATA_ROOT")
    if configured:
        return Path(configured).expanduser()
    workspace = os.environ.get("WORKSPACE_DIR")
    if workspace:
        return Path(workspace) / "flight-data"
    # <workspace>/tools/III-Drone-MCP/iii_drone_mcp/flight_layout.py
    inferred = Path(__file__).resolve().parents[3]
    if (inferred / "src").is_dir() and (inferred / "setup").is_dir():
        return inferred / "flight-data"
    return DEFAULT_FLIGHT_DATA_ROOT


def read_record(flight_dir: str | Path) -> dict[str, Any]:
    """``flight.yaml`` as a dict; empty when absent or unreadable."""
    try:
        data = yaml.safe_load((Path(flight_dir) / FLIGHT_FILE).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def read_timeline(flight_dir: str | Path) -> list[dict[str, Any]]:
    """The flight's events in file order; unreadable lines are skipped."""
    events: list[dict[str, Any]] = []
    try:
        with (Path(flight_dir) / TIMELINE_FILE).open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    events.append(event)
    except OSError:
        pass
    return events


def _directory_size(path: Path) -> int:
    size = 0
    for directory, _, names in os.walk(path):
        for name in names:
            try:
                size += os.stat(os.path.join(directory, name)).st_size
            except OSError:
                continue
    return size


def rosbag_summary(flight_dir: str | Path) -> dict[str, Any]:
    bag = Path(flight_dir) / ROSBAG_DIRECTORY
    mcaps = sorted(bag.glob("*.mcap")) if bag.is_dir() else []
    return {
        "path": str(bag),
        "exists": bag.is_dir(),
        "finished": (bag / "metadata.yaml").is_file(),
        "mcap_files": [path.name for path in mcaps],
        "size_bytes": _directory_size(bag) if bag.is_dir() else 0,
    }


def log_entities(flight_dir: str | Path) -> list[str]:
    """The nodes with a ``logs/<node>/output.log`` in the flight."""
    logs = Path(flight_dir) / LOGS_DIRECTORY
    if not logs.is_dir():
        return []
    return sorted(path.parent.name for path in logs.glob("*/output.log"))


def flight_row(root: Path, flight_dir: Path) -> dict[str, Any]:
    record = read_record(flight_dir)
    profile = flight_dir.parent.parent.name
    started = parse_utc(record.get("started_at")) or parse_utc(flight_dir.name)
    ended = parse_utc(record.get("ended_at"))
    takeoffs = int(record.get("takeoffs") or 0)
    px4_logs = [dict(entry) for entry in (record.get("px4_logs") or []) if isinstance(entry, dict)]
    partial = any(p.name.endswith(".part") for p in (flight_dir / PX4_DIRECTORY).glob("*")) \
        if (flight_dir / PX4_DIRECTORY).is_dir() else False
    return {
        "id": str(record.get("id") or flight_dir.name),
        "path": flight_dir.relative_to(root).as_posix(),
        "directory": str(flight_dir),
        "profile": str(record.get("profile") or profile),
        "started_at": _iso(started),
        "start_reason": record.get("start_reason"),
        "ended_at": _iso(ended),
        "end_reason": record.get("end_reason"),
        "previous": record.get("previous"),
        "next": record.get("next"),
        "flown": bool(record.get("flown")) or takeoffs > 0,
        "takeoffs": takeoffs,
        "airborne_seconds": float(record.get("airborne_seconds") or 0.0),
        "missions": [str(m) for m in (record.get("missions") or [])],
        "custom_operations": int(record.get("custom_operations") or 0),
        "px4_logs": px4_logs,
        "px4_log_downloading": partial or any(e.get("state") == "downloading" for e in px4_logs),
        # PX4's SD card is the store: logs a flight names on_px4 are downloaded
        # by 'iii flight-data pull' (pending: an older daemon's on_px4).
        "px4_logs_on_px4": sum(1 for e in px4_logs if e.get("state") in ("on_px4", "pending", "downloading")),
        "px4_logs_missing": sum(1 for e in px4_logs if e.get("state") == "missing"),
        "rosbag": rosbag_summary(flight_dir),
        "has_record": bool(record),
        "open": False,
        "cut_off": False,
    }


def flight_directories(root: str | Path, profile: str | None = None) -> list[Path]:
    """``<root>/<profile>/<date>/<id>/`` holding a ``flight.yaml``, oldest first per profile."""
    base = Path(root)
    if not base.is_dir():
        return []
    profiles = [base / profile] if profile else sorted(p for p in base.iterdir() if p.is_dir())
    found: list[Path] = []
    for profile_dir in profiles:
        if profile_dir.name.startswith(".") or not profile_dir.is_dir():
            continue
        flights = [
            flight
            for day in profile_dir.iterdir()
            if _DATE.match(day.name) and day.is_dir()
            for flight in day.iterdir()
            if flight.is_dir() and (flight / FLIGHT_FILE).is_file()
        ]
        found.extend(sorted(flights, key=lambda path: _flight_order(path.name)))
    return found


def list_flights(root: str | Path, profile: str | None = None) -> list[dict[str, Any]]:
    """Every flight under ``root`` (one profile or all), oldest first.

    Only the newest flight of a profile can be open; an older flight without
    an end was cut off (daemon restart or power loss). ``end_bound`` is the
    end, else the next flight's start (cut off), else None (open).
    """
    base = Path(root)
    rows: list[dict[str, Any]] = []
    by_profile: dict[str, list[dict[str, Any]]] = {}
    for flight_dir in flight_directories(base, profile):
        row = flight_row(base, flight_dir)
        by_profile.setdefault(flight_dir.parent.parent.name, []).append(row)
    for profile_rows in by_profile.values():
        for index, row in enumerate(profile_rows):
            following = profile_rows[index + 1] if index + 1 < len(profile_rows) else None
            if row["ended_at"]:
                row["end_bound"] = row["ended_at"]
            elif following is not None:
                row["cut_off"] = True
                row["end_bound"] = following["started_at"]
            else:
                row["open"] = True
                row["end_bound"] = None
        rows.extend(profile_rows)
    rows.sort(key=lambda row: (row["started_at"] or "", _flight_order(row["id"])))
    return rows


def select_flights(
    rows: Iterable[dict[str, Any]],
    *,
    since: Any = None,
    until: Any = None,
    flown_only: bool = False,
    mission_id: str | None = None,
) -> list[dict[str, Any]]:
    """Flights that overlap [since, until] (UTC), optionally flown or with a mission.

    Flight ids are named to the second, so ``since`` and ``until`` are
    compared at second resolution. An open flight reaches to now.
    """
    lower = parse_utc(since)
    if lower is not None:
        lower = lower.replace(microsecond=0)
    upper = parse_utc(until)
    selected = []
    for row in rows:
        started = parse_utc(row.get("started_at"))
        if started is None:
            continue
        end = parse_utc(row.get("end_bound", row.get("ended_at")))
        if upper is not None and started > upper:
            continue
        if lower is not None and end is not None and end < lower:
            continue
        if flown_only and not row.get("flown"):
            continue
        if mission_id and str(mission_id) not in (row.get("missions") or []):
            continue
        selected.append(row)
    return selected


def find_flight(rows: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    """A flight by id, ``<profile>/<date>/<id>`` path, ``latest`` (newest flown) or ``open``."""
    name = str(name or "").strip().strip("/")
    if name == "latest":
        flown = [row for row in rows if row.get("flown")]
        return flown[-1] if flown else None
    if name == "open":
        current = [row for row in rows if row.get("open")]
        return current[-1] if current else None
    for key in ("path", "id"):
        match = [row for row in rows if row.get(key) == name]
        if match:
            return match[-1]
    return None


# ----------------------------------------------------------------- timeline


def _duration(value: Any) -> str:
    """Seconds as ``41 s``, ``3 min 5 s`` or ``2 h 4 min`` (as ``iii flight-data``)."""
    try:
        seconds = max(0, int(round(float(value))))
    except (TypeError, ValueError):
        return "?"
    if seconds < 60:
        return f"{seconds} s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes} min {seconds} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min"


def _tries(event: dict[str, Any]) -> str:
    tries = int(event.get("tries") or 1)
    return f" after {tries} tries" if tries > 1 else ""


def _reason(event: dict[str, Any]) -> str:
    return f" ({event['reason']})" if event.get("reason") else ""


def _px4_reboot_note(name: str, event: dict[str, Any]) -> str:
    if name == "px4_reboot":
        detail = "reboot requested (iii px4 reboot)"
        if event.get("forced"):
            detail += ", forced"
        if event.get("overridden"):
            detail += ", overriding " + ", ".join(str(o) for o in event["overridden"])
        return detail
    if name == "px4_reboot_completed":
        detail = f"rebooted (planned) in {_duration(event.get('seconds'))}"
        if event.get("heartbeat_after_seconds") is not None:
            detail += f"; heartbeat back after {_duration(event['heartbeat_after_seconds'])}"
        return detail
    return f"reboot failed after {_duration(event.get('seconds'))}: {event.get('error') or 'no error given'}"


def _px4_listing_note(event: dict[str, Any]) -> str:
    if event.get("result") == "failed":
        return f"log listing failed{_tries(event)}{_reason(event)}: {event.get('error') or 'no error given'}"
    detail = f"logs listed{_tries(event)}{_reason(event)}"
    if event.get("logs") is not None:
        detail += f": {event['logs']} on PX4, {int(event.get('new') or 0)} new"
    if event.get("sd_card_error"):
        detail += f"; SD card not read: {event['sd_card_error']}"
    return detail


def _px4_sd_card_note(event: dict[str, Any]) -> str:
    if event.get("result") == "failed":
        return f"SD card read failed{_tries(event)}{_reason(event)}: {event.get('error') or 'no error given'}"
    return f"SD card read{_tries(event)}{_reason(event)}"


PX4_LOG_EVENTS = ("px4_log_listed", "px4_log_pulled", "px4_log_staged", "px4_log_missing", "px4_log_download_started",
                  "px4_log_download_failed", "px4_log_torn", "px4_log_renamed")


def _px4_log_note(name: str, event: dict[str, Any]) -> str:
    file = event.get("file")
    if name == "px4_log_download_failed":
        return f"{file} download failed: {event.get('error')}"
    if name == "px4_log_torn":
        return (f"{file} torn ({event.get('found_size')} of {event.get('size')} bytes), deleted; "
                f"on PX4 again as {event.get('listed_as')}")
    if name == "px4_log_renamed":
        return f"{file} renamed from {event.get('renamed_from')}"
    return f"{file} " + {"px4_log_listed": "on PX4", "px4_log_pulled": "pulled", "px4_log_staged": "pulled",
                         "px4_log_missing": "missing (PX4 no longer has it)",
                         "px4_log_download_started": "downloading"}[name]


def event_note(event: dict[str, Any]) -> tuple[str, str] | None:
    """An instant on the timeline as (kind, detail), as ``iii flight-data info`` shows it.

    None for events shown otherwise: ``flight_opened`` and ``flight_closed``
    are the record's start and end; takeoffs, landings, missions and custom
    operations are segments; ``segments`` groups ``node_started`` and
    ``node_stopped``.
    """
    name = str(event.get("event"))
    if name in ("armed", "disarmed"):
        return "vehicle", name
    if name in ("gripper_closed", "gripper_opened"):
        return "gripper", name.split("_", 1)[1]
    if name == "cut_held":
        return "held open", str(event.get("reason") or "").replace("_", " ")
    if name in PX4_LOG_EVENTS:
        return "PX4 log", _px4_log_note(name, event)
    if name == "px4_log_started_before_flight":
        return "PX4 log", "started before this flight (PX4 booted before III)"
    if name in ("px4_reboot", "px4_reboot_completed", "px4_reboot_failed"):
        return "PX4", _px4_reboot_note(name, event)
    if name == "px4_log_listing":
        return "PX4", _px4_listing_note(event)
    if name == "px4_sd_card":
        return "PX4", _px4_sd_card_note(event)
    if name == "px4_clock_set":
        detail = str(event.get("detail") or "")
        detail = detail[4:] if detail.startswith("PX4 ") else detail
        return "PX4", detail or f"clock set ({event.get('offset_seconds')} s off UTC)"
    if name == "clock_unsynchronized":
        return "clock", "onboard clock not synchronized" + (f": {event['detail']}" if event.get("detail") else "")
    if name == "clock_synchronized":
        corrected = float(event.get("corrected_seconds") or 0.0)
        return "clock", "onboard clock synchronized" + (
            f"; times before corrected by {_duration(abs(corrected))}" if corrected else "")
    if name == "flight_renamed":
        return "flight", f"renamed from {event.get('previous_id')} (clock step)"
    if name == "recording_started":
        return "rosbag", f"{event.get('bag') or 'rosbag'} recording started"
    if name == "recording_stopped":
        return "rosbag", f"{event.get('bag') or 'rosbag'} recording stopped" + (
            f": {event['error']}" if event.get("error") else "")
    if name == "recording_dropped":
        return "rosbag", f"{event.get('bag') or 'rosbag'} dropped" + _reason(event)
    if name == "error":
        return "error", str(event.get("detail") or "")
    if name in ("system_request", "system_request_result"):
        return _request_note(name, event)
    return None


def _request_note(name: str, event: dict[str, Any]) -> tuple[str, str]:
    """``system_request`` and ``system_request_result``: who asked for what (docs/flight-data.md "Requests")."""
    command = event.get("command")
    outcome = event.get("outcome")
    if name == "system_request":
        requester = event.get("requester") if isinstance(event.get("requester"), dict) else {}
        by = event.get("by") or requester.get("kind") or "an unknown requester"
        detail = f"{command} {outcome} by {by}"
    else:
        detail = f"{command} {outcome}"
        if event.get("seconds") is not None:
            detail += f" after {event['seconds']} s"
    if event.get("operation_id"):
        detail += f" (operation {event['operation_id']})"
    if event.get("error"):
        detail += f": {event['error']}"
    return "request", detail


def _fields(event: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in event.items() if key not in ("t", "event")}


def segments(record: dict[str, Any], events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ground before the first arm, each airborne stretch, each mission run, each custom operation.

    The same reading of the timeline as ``iii flight-data info``; every other
    event shown is an instant (``end`` None) with its ``event`` name, its
    ``fields`` and a readable ``detail`` (``event_note``): arming, the
    gripper, held cuts, PX4 logs, PX4 reboots, PX4 log listings and SD card
    reads (``result``, ``tries``), the clocks, the recording and errors.
    Consecutive node starts or stops for the same reason are one instant
    (``kind`` ``nodes``, ``fields.nodes``).
    """
    events = list(events)
    started = parse_utc(record.get("started_at"))
    ended = parse_utc(record.get("ended_at"))
    out: list[tuple[datetime | None, dict[str, Any]]] = []

    def add(kind: str, start: datetime | None, end: datetime | None, detail: str = "", **extra: Any) -> None:
        out.append((start, {"kind": kind, "start": _iso(start), "end": _iso(end), "detail": detail, **extra}))

    first_arm = next((parse_utc(e.get("t")) for e in events if e.get("event") == "armed"), None)
    add("ground", started, first_arm or ended, "before the first arm" if first_arm else "never armed")
    open_since: dict[str, tuple[datetime | None, str]] = {}
    nodes: list[Any] = []  # [event name, reason, first time, [node, ...]] of the open group

    def close_nodes() -> None:
        if nodes:
            name, reason, when, names = nodes
            verb = "started" if name == "node_started" else "stopped"
            who = ", ".join(names) if len(names) <= 3 else f"{len(names)} nodes"
            add("nodes", when, None, f"{who} {verb}" + (f" ({reason})" if reason else ""), event=name,
                fields={"nodes": list(names), "reason": reason or None})
            nodes.clear()

    for event in events:
        name, when = str(event.get("event")), parse_utc(event.get("t"))
        if name in ("node_started", "node_stopped"):
            reason = str(event.get("reason") or "")
            if not nodes or nodes[0] != name or nodes[1] != reason:
                close_nodes()
                nodes.extend([name, reason, when, []])
            nodes[3].append(str(event.get("node") or "?"))
            continue
        close_nodes()
        if name == "takeoff":
            open_since["airborne"] = (when, "")
        elif name == "landed" and "airborne" in open_since:
            add("airborne", open_since.pop("airborne")[0], when)
        elif name == "mission_started":
            open_since["mission"] = (when, str(event.get("mission_id") or "?"))
        elif name == "mission_ended" and "mission" in open_since:
            since, mission = open_since.pop("mission")
            add("mission", since, when, mission + (f" ({event['result']})" if event.get("result") else ""))
        elif name == "custom_operation_started":
            open_since["custom operation"] = (when, str(event.get("operation_id") or ""))
        elif name == "custom_operation_ended" and "custom operation" in open_since:
            since, operation = open_since.pop("custom operation")
            add("custom operation", since, when, operation)
        else:
            note = event_note(event)
            if note is not None:
                if name == "px4_log_started_before_flight":
                    when = parse_utc(event.get("log_start") or event.get("px4_boot")) or when
                add(note[0], when, None, note[1], event=name, fields=_fields(event))
    close_nodes()
    for kind, (since, detail) in open_since.items():
        add(kind, since, None, (detail + " (no end recorded)").strip())
    floor = datetime.min.replace(tzinfo=timezone.utc)
    return [segment for _, segment in sorted(out, key=lambda item: item[0] or floor)]


# ------------------------------------------------------------------- status


def runtime_api_url() -> str:
    url = os.environ.get("III_RUNTIME_API_URL")
    if url:
        return url.rstrip("/")
    return f"http://127.0.0.1:{os.environ.get('III_RUNTIME_API_PORT', '8765')}"


def fetch_status(url: str | None = None, timeout_sec: float = 5.0) -> dict[str, Any]:
    """The system daemon's flight data state from the Runtime API (sessionless).

    Raises ``RuntimeError`` when the Runtime API cannot answer.
    """
    base = (url or runtime_api_url()).rstrip("/")
    request = Request(f"{base}{STATUS_PATH}", headers={"Accept": "application/json"})
    try:
        with urlopen(request, timeout=timeout_sec) as response:
            body = response.read().decode("utf-8")
    except HTTPError as exc:
        raise RuntimeError(f"{base}{STATUS_PATH}: HTTP {exc.code}") from exc
    except (URLError, OSError) as exc:
        raise RuntimeError(f"Runtime API unavailable at {base}: {getattr(exc, 'reason', exc)}") from exc
    try:
        state = json.loads(body) if body else {}
    except ValueError as exc:
        raise RuntimeError(f"{base}{STATUS_PATH} returned invalid JSON") from exc
    if not isinstance(state, dict):
        raise RuntimeError(f"{base}{STATUS_PATH} returned {type(state).__name__}, not an object")
    return state


def unwrap_daemon_status(reply: Any) -> dict[str, Any]:
    """The flight data state in a daemon reply (bare, or under ``flight_data``)."""
    if isinstance(reply, dict) and isinstance(reply.get("flight_data"), dict):
        return dict(reply["flight_data"])
    return dict(reply) if isinstance(reply, dict) else {}


def summarize_status(state: dict[str, Any]) -> str:
    flight = state.get("flight") or {}
    parts = [f"flight {flight.get('id')} open" if flight else "no flight open"]
    recording = state.get("recording") or {}
    parts.append("recording" if recording.get("active") else "not recording")
    px4_log = state.get("px4_log") or {}
    if px4_log.get("state"):
        line = f"PX4 log {px4_log['state']}"
        if px4_log.get("file"):
            line += f" {px4_log['file']}"
        if px4_log.get("blocking"):
            line += " (arming refused while it downloads)"
        parts.append(line)
    if px4_log.get("pending_count"):
        parts.append(f"{px4_log['pending_count']} PX4 log(s) on PX4 not pulled")
    if px4_log.get("missing_count"):
        parts.append(f"{px4_log['missing_count']} PX4 log(s) missing")
    if px4_log.get("warning"):
        parts.append(str(px4_log["warning"]))
    return "; ".join(parts)
