"""Discovery of the automatic rosbag recorder's bags.

The rosbag_recorder node records every flight by itself while III runs and
starts a new bag at every segment change. Bags live on the runtime host at
``<artifact_root>/<YYYY-MM-DD>/<segment>/<YYYY-MM-DD_HH-MM-SSZ>/`` (UTC), with
``artifact_root`` = ``/home/iii/ws/flight-data/<runtime profile>/rosbags``
(the recorder's status reports it), where
the segment is ``manual``, ``custom-operation`` or the mission catalog id. Each
bag directory holds the rosbag2 files (``metadata.yaml``, ``*.mcap``) and a
``segment.yaml`` with segment, mission_id, flight_id, started_at, start_reason,
ended_at, end_reason, profile and topics.

This module is ROS-free so the MCP tools, suites and tests share it.
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import re
from typing import Any, Iterable

import yaml


FLIGHT_DATA_ROOT = "/home/iii/ws/flight-data"
MANUAL_SEGMENT = "manual"
CUSTOM_OPERATION_SEGMENT = "custom-operation"
NON_MISSION_SEGMENTS = frozenset({MANUAL_SEGMENT, CUSTOM_OPERATION_SEGMENT})

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_BAG_NAME_FORMAT = "%Y-%m-%d_%H-%M-%SZ"


def parse_utc(value: Any) -> datetime | None:
    """An ISO 8601 or bag-directory timestamp as an aware UTC datetime."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.strptime(text, _BAG_NAME_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _segment_metadata(bag_dir: Path) -> dict[str, Any]:
    path = bag_dir / "segment.yaml"
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _directory_size(path: Path) -> int:
    size = 0
    for file in path.rglob("*"):
        try:
            if file.is_file():
                size += file.stat().st_size
        except OSError:
            continue
    return size


def bag_row(artifact_root: Path, bag_dir: Path) -> dict[str, Any] | None:
    """One recorder bag as a row; None for a directory outside the layout."""
    try:
        relative = bag_dir.relative_to(artifact_root)
    except ValueError:
        return None
    parts = relative.parts
    if len(parts) != 3 or not _DATE.match(parts[0]):
        return None
    name_started_at = parse_utc(parts[2])
    if name_started_at is None:
        return None
    metadata = _segment_metadata(bag_dir)
    started_at = parse_utc(metadata.get("started_at")) or name_started_at
    ended_at = parse_utc(metadata.get("ended_at"))
    return {
        "recording_id": relative.as_posix(),
        "path": str(bag_dir),
        "segment": str(metadata.get("segment") or parts[1]),
        "mission_id": metadata.get("mission_id") or None,
        "flight_id": metadata.get("flight_id") or None,
        "profile": metadata.get("profile") or None,
        "started_at": started_at.isoformat(),
        "start_reason": metadata.get("start_reason") or None,
        "ended_at": ended_at.isoformat() if ended_at else None,
        "end_reason": metadata.get("end_reason") or None,
        "finished": (bag_dir / "metadata.yaml").is_file(),
        "has_segment_metadata": bool(metadata),
        "size_bytes": _directory_size(bag_dir),
    }


def default_artifact_root(profile: str | None = None) -> str:
    """The recorder's directory for ``profile`` (default: this host's runtime profile)."""
    return f"{FLIGHT_DATA_ROOT}/{profile or os.environ.get('III_SYSTEM_PROFILE') or 'unknown'}/rosbags"


def list_bags(artifact_root: str | Path) -> list[dict[str, Any]]:
    """Every recorder bag under ``artifact_root``, oldest first."""
    root = Path(artifact_root)
    if not root.is_dir():
        return []
    rows = []
    for bag_dir in root.glob("*/*/*"):
        if not bag_dir.is_dir():
            continue
        row = bag_row(root, bag_dir)
        if row is not None:
            rows.append(row)
    rows.sort(key=lambda row: (row["started_at"], row["recording_id"]))
    return rows


def select_bags(
    rows: Iterable[dict[str, Any]],
    *,
    since: Any = None,
    until: Any = None,
    segments: Iterable[str] | None = None,
    missions_only: bool = False,
) -> list[dict[str, Any]]:
    """Bags whose start falls in [since, until] and whose segment matches.

    Bag directories are named to the second, so ``since`` is compared at
    second resolution. ``missions_only`` keeps mission catalog segments, i.e.
    neither ``manual`` nor ``custom-operation``.
    """
    lower = parse_utc(since)
    if lower is not None:
        lower = lower.replace(microsecond=0)
    upper = parse_utc(until)
    wanted = {str(segment) for segment in segments} if segments else None
    selected = []
    for row in rows:
        started_at = parse_utc(row.get("started_at"))
        if started_at is None:
            continue
        if lower is not None and started_at < lower:
            continue
        if upper is not None and started_at > upper:
            continue
        segment = str(row.get("segment") or "")
        if wanted is not None and segment not in wanted:
            continue
        if missions_only and (not segment or segment in NON_MISSION_SEGMENTS):
            continue
        selected.append(row)
    return selected
