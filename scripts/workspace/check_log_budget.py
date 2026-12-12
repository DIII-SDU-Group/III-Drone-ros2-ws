#!/usr/bin/env python3
"""Log budget of one flight record (docs/logging-conventions.md, logging audit L4).

Run after a SIM or HIL qualification run on the flight it recorded. It reads
every process's console (``logs/<entity>/output.log``) and the journal copies
(``logs/journal/*.log``), turns each line into a template (numbers, ids and
hex values masked) and fails when

- one template exceeds ``--max-per-min`` (60) lines per minute (and
  ``--min-count`` lines in all, so a short flight's start lines do not count),
- or, with ``--clean`` (a nominal run), WARN and ERROR lines exceed
  ``--max-warn-per-min`` (5) per minute in all (and ``--min-warn-count`` (3)
  lines, so one degraded-perception or transport-loss WARN in a short flight
  does not count: 1 line in 10 s is 6/min).

The minutes are the flight's (``flight.yaml`` ``started_at`` to ``ended_at``,
else the span of the console timestamps). ``--json`` prints the counts for a
before/after comparison.

**A PX4 SITL start (SIM flights only).** mavsdk_server's ``User callback
queue slow`` lines within ``SITL_START_WINDOW_S`` (10 s) after it discovered
PX4 (its ``Discovered 1 component`` line with no heartbeat timeout in the
20 s before it, or around the start of a flight a boot opened: the SIM
harness starts PX4 SITL seconds before ``iii system boot``, so the discovery
precedes the flight's journal copy) are a SITL-start burst:
PX4 SITL sends its first seconds of heartbeats far faster than 1 Hz (MAVSDK's
callback statistics: about 1,100 callbacks/s for 5 s against 44/s steady,
int3 2026-12-12), and the queue passes 10 entries for a moment (it peaked
at 27). They are left out of the WARN/ERROR budget and counted as
``sitl_start_queue_slow``; a queue of 50 or more still counts (the
leaked-subscription fan-out of 2026-12-11 reached 98 at SITL starts). A
real flight controller sends 1 Hz heartbeats from its boot, so the ``real``,
``opti_track`` and ``hil`` profiles (and a flight of unknown profile) never
exempt them; ``User callback queue overflown`` is never exempt.

Usage: ``check_log_budget.py [--clean] [--json] FLIGHT_DIR``
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
import json
from pathlib import Path
import re
import sys

import yaml

LEVELS = ("DEBUG", "INFO", "WARN", "ERROR", "FATAL")
# rcutils: ``[WARN] [1791790692.683498779] [rcl]: text``
RCUTILS = re.compile(r"^\[(DEBUG|INFO|WARN|ERROR|FATAL)\]\s+\[(\d+\.\d+)\]\s+\[([^\]]*)\]:\s?(.*)$")
# journal copy: ``2026-12-03T15:19:07.855394+00:00 host unit[pid]: <4>WARNING [iii.daemon] text``
JOURNAL = re.compile(r"^(\d{4}-\d\d-\d\dT[\d:.]+[+-]\d\d:\d\d)\s+\S+\s+[^:]+:\s?(.*)$")
# mavsdk_server (the PX4 link's journal): ``[06:40:32|Warn ] User callback queue slow``
MAVSDK = re.compile(r"^\[\d\d:\d\d:\d\d\|(Debug|Info|Warn|Error)\s*\]\s?(.*)$")
# mavsdk_server's warnings that are normal operation: PX4 acknowledges the
# commands III's ROS side sends over DDS (mode changes, message requests) on
# MAVLink too, and mavsdk_server did not send them.
MAVSDK_EXPECTED = ("Received ack for not-existing command",)
# A PX4 SITL start (module docstring): SIM flights only.
SITL_START_WINDOW_S = 10.0
SITL_START_PROFILES = frozenset({"sim"})
MAVSDK_DISCOVERED = ("Discovered 1 component", "System discovered", "New system on")
MAVSDK_QUEUE_SLOW = "User callback queue slow"
MAVSDK_TIMEOUT = "heartbeats timed out"
# A SITL restart (teardown, start) leaves PX4 away far longer than this; a
# rediscovery this soon after a heartbeat timeout is PX4 resuming in flight.
SITL_RESTART_GAP_S = 20.0
# The SITL-start floods measured peaked at a queue of 27; a deeper queue at a
# SITL start is the leaked-subscription fan-out of 2026-12-11 (to 98 and
# overflowing) coming back, and counts.
SITL_START_MAX_QUEUE = 50
QUEUE_SIZE = re.compile(r"queue size: (\d+)")
SITL_START_LEVEL = "SITL_START"
PYTHON_LEVEL = re.compile(r"^(?:<\d>)?(?:[\d\-: ,.]+\s)?(DEBUG|INFO|WARNING|ERROR|CRITICAL):?\s+(?:\[([^\]]+)\]\s+)?(.*)$")
MASKS = (
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<uuid>"),
    (re.compile(r"\b\d{4}-\d\d-\d\d[_T ][\d:\-.]+Z?\b"), "<time>"),
    (re.compile(r"\b0x[0-9a-f]+\b", re.I), "<hex>"),
    (re.compile(r"[-+]?\d+(?:\.\d+)?(?:e[-+]?\d+)?", re.I), "#"),
)


@dataclass
class Budget:
    lines: int = 0
    by_level: Counter = field(default_factory=Counter)
    templates: Counter = field(default_factory=Counter)
    warnings: Counter = field(default_factory=Counter)
    sitl_start_queue_slow: int = 0
    first: float | None = None
    last: float | None = None

    def stamp(self, seconds: float) -> None:
        self.first = seconds if self.first is None else min(self.first, seconds)
        self.last = seconds if self.last is None else max(self.last, seconds)


def template(text: str) -> str:
    for pattern, mask in MASKS:
        text = pattern.sub(mask, text)
    return re.sub(r"\s+", " ", text).strip()[:200]


def classify(line: str) -> tuple[str, str, str, float | None]:
    """``(level, logger, message, epoch seconds)`` of one console or journal line."""
    match = RCUTILS.match(line)
    if match:
        return match.group(1), match.group(3), match.group(4), float(match.group(2))
    seconds = None
    journal = JOURNAL.match(line)
    if journal:
        try:
            seconds = datetime.fromisoformat(journal.group(1)).timestamp()
        except ValueError:  # silent: an unparsable stamp only leaves the line unstamped
            seconds = None
        line = journal.group(2)
    mavsdk = MAVSDK.match(line)
    if mavsdk:
        # Its WARN and ERROR lines count like any node's (they were RAW, so a
        # clean run's budget never saw a callback queue overflow).
        level = mavsdk.group(1).upper()
        if level == "WARN" and mavsdk.group(2).startswith(MAVSDK_EXPECTED):
            level = "INFO"
        return level, "mavsdk", mavsdk.group(2), seconds
    python = PYTHON_LEVEL.match(line)
    if python:
        level = {"WARNING": "WARN", "CRITICAL": "FATAL"}.get(python.group(1), python.group(1))
        return level, python.group(2) or "", python.group(3), seconds
    return "RAW", "", line, seconds


def _queue_size(message: str) -> int:
    match = QUEUE_SIZE.search(message)
    return int(match.group(1)) if match else SITL_START_MAX_QUEUE


def flight_profile(flight: Path) -> str | None:
    """``flight.yaml`` ``profile``, else the tree's ``<root>/<profile>/<date>/<flight>``."""
    try:
        document = yaml.safe_load((flight / "flight.yaml").read_text(encoding="utf-8")) or {}
        if document.get("profile"):
            return str(document["profile"])
    except (OSError, AttributeError, yaml.YAMLError):  # silent: the tree's layout stands in
        pass
    parent = flight.resolve().parent
    return parent.parent.name if parent.parent.name else None


def sitl_starts(flight: Path) -> list[tuple[float, float]]:
    """The windows of PX4 SITL starts around this flight, as (from, to) epoch seconds.

    A discovery in the PX4 link's journal copy that no heartbeat timeout
    preceded within ``SITL_RESTART_GAP_S`` (a SITL start; a PX4 that only went
    quiet for a moment in flight is rediscovered right after its timeout and
    stays budgeted) opens ``SITL_START_WINDOW_S``. A flight a boot opened
    covers ``SITL_START_WINDOW_S`` on either side of its start: the discovery
    falls just before its journal copy begins.
    """
    windows = []
    journal = flight / "logs" / "journal" / "px4_link.log"
    if journal.is_file():
        timeouts: list[float] = []
        for raw in journal.read_text(encoding="utf-8", errors="replace").splitlines():
            seconds = None
            if MAVSDK_TIMEOUT in raw or any(marker in raw for marker in MAVSDK_DISCOVERED):
                seconds = classify(raw)[3]
            if seconds is None:
                continue
            if MAVSDK_TIMEOUT in raw:
                timeouts.append(seconds)
            elif not any(0.0 <= seconds - timeout <= SITL_RESTART_GAP_S for timeout in timeouts):
                windows.append((seconds, seconds + SITL_START_WINDOW_S))
    try:
        first = (flight / "timeline.jsonl").read_text(encoding="utf-8").splitlines()[0]
        event = json.loads(first)
        if event.get("event") == "flight_opened" and event.get("reason") == "iii_boot":
            opened = datetime.fromisoformat(str(event["t"]).replace("Z", "+00:00")).timestamp()
            windows.append((opened - SITL_START_WINDOW_S, opened + SITL_START_WINDOW_S))
    except (OSError, IndexError, ValueError, KeyError, TypeError):  # silent: no boot-opened start
        pass
    return windows


def scan(flight: Path, *, exclude: tuple[str, ...] = ()) -> Budget:
    budget = Budget()
    logs = flight / "logs"
    starts = sitl_starts(flight) if flight_profile(flight) in SITL_START_PROFILES else []
    for path in sorted(logs.glob("*/*.log")) if logs.is_dir() else []:
        entity = path.parent.name
        if entity in exclude:
            continue
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not raw.strip():
                continue
            level, logger, message, seconds = classify(raw)
            if level == "DEBUG":
                continue
            if (
                starts
                and logger == "mavsdk"
                and level == "WARN"
                and message.startswith(MAVSDK_QUEUE_SLOW)
                and _queue_size(message) < SITL_START_MAX_QUEUE
                and seconds is not None
                and any(begin <= seconds <= end for begin, end in starts)
            ):
                level = SITL_START_LEVEL
                budget.sitl_start_queue_slow += 1
            if seconds is not None:
                budget.stamp(seconds)
            budget.lines += 1
            budget.by_level[level] += 1
            key = f"{entity} {level} [{logger}] {template(message)}"
            budget.templates[key] += 1
            if level in ("WARN", "ERROR", "FATAL"):
                budget.warnings[key] += 1
    return budget


def flight_minutes(flight: Path, budget: Budget) -> float:
    try:
        document = yaml.safe_load((flight / "flight.yaml").read_text(encoding="utf-8")) or {}
        start = datetime.fromisoformat(str(document["started_at"]).replace("Z", "+00:00"))
        end = datetime.fromisoformat(str(document["ended_at"]).replace("Z", "+00:00"))
        minutes = (end - start).total_seconds() / 60.0
        if minutes > 0:
            return minutes
    except (OSError, KeyError, TypeError, ValueError, yaml.YAMLError):  # silent: the console span stands in
        pass
    if budget.first is not None and budget.last is not None and budget.last > budget.first:
        return (budget.last - budget.first) / 60.0
    return 1.0


def check(flight: Path, *, clean: bool, max_per_min: float, min_count: int, max_warn_per_min: float,
          exclude: tuple[str, ...] = (), min_warn_count: int = 3) -> tuple[dict, list[str]]:
    budget = scan(flight, exclude=exclude)
    minutes = max(flight_minutes(flight, budget), 1.0 / 60.0)
    failures = []
    for key, count in budget.templates.most_common():
        rate = count / minutes
        if count >= min_count and rate > max_per_min:
            failures.append(f"template over budget: {rate:.0f}/min ({count} lines): {key}")
    warn_count = sum(budget.warnings.values())
    if clean and warn_count >= min_warn_count and warn_count / minutes > max_warn_per_min:
        failures.append(
            f"WARN/ERROR over budget in a clean run: {warn_count / minutes:.1f}/min ({warn_count} lines)"
        )
    report = {
        "flight": str(flight),
        "minutes": round(minutes, 2),
        "lines": budget.lines,
        "lines_per_min": round(budget.lines / minutes, 1),
        "by_level": dict(budget.by_level),
        "warn_error": warn_count,
        # mavsdk_server's queue-slow lines of a PX4 SITL start (SIM only): not budgeted.
        "sitl_start_queue_slow": budget.sitl_start_queue_slow,
        "top_templates": [{"count": c, "template": k} for k, c in budget.templates.most_common(15)],
        "warnings": [{"count": c, "template": k} for k, c in budget.warnings.most_common(50)],
    }
    return report, failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("flight", type=Path)
    parser.add_argument("--clean", action="store_true", help="a nominal run: WARN/ERROR are budgeted too")
    parser.add_argument("--max-per-min", type=float, default=60.0)
    parser.add_argument("--min-count", type=int, default=20)
    parser.add_argument("--max-warn-per-min", type=float, default=5.0)
    parser.add_argument("--min-warn-count", type=int, default=3,
                        help="with --clean, fewer WARN/ERROR lines in all never fail the rate")
    parser.add_argument("--exclude", action="append", default=[], help="an entity (logs/<entity>) to leave out")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report, failures = check(
        args.flight, clean=args.clean, max_per_min=args.max_per_min, min_count=args.min_count,
        max_warn_per_min=args.max_warn_per_min, exclude=tuple(args.exclude),
        min_warn_count=args.min_warn_count,
    )
    if args.json:
        print(json.dumps({**report, "failures": failures}, indent=2))
    else:
        print(f"{report['flight']}: {report['lines']} lines in {report['minutes']} min "
              f"({report['lines_per_min']}/min), WARN/ERROR {report['warn_error']}, {report['by_level']}")
        if report["sitl_start_queue_slow"]:
            print(f"  PX4 SITL start: {report['sitl_start_queue_slow']} mavsdk_server queue-slow line(s) "
                  "not budgeted (SIM only)")
        for entry in report["top_templates"][:10]:
            print(f"  {entry['count']:6d}  {entry['template']}")
        if report["warnings"]:
            print("WARN/ERROR:")
            for entry in report["warnings"]:
                print(f"  {entry['count']:6d}  {entry['template']}")
        for failure in failures:
            print(f"FAIL: {failure}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
