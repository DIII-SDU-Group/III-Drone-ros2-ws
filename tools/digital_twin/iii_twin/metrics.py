"""Per-flight perception metrics against the true conductors.

- ``line_errors``: every mapper line message: its nearest true conductor,
  3D / lateral / vertical distance and direction error, over time.
- ``duplicates_and_misses``: per mapper message, lines matched to the same
  conductor (duplicates), lines matched to none (ghosts), and conductors the
  radar returned from in that window with no line on them (missed).
- ``final_hover``: the last steady hover under a conductor (the P2 approach
  ends 1.5 m below one): its actual distance below that conductor.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import rotations
from .conductors import ConductorSet
from .trajectory import Trajectory


def line_errors(t_ns: np.ndarray, ids: np.ndarray, pos_gz: np.ndarray, dir_gz: np.ndarray,
                conductors: ConductorSet, in_fov: np.ndarray | None = None) -> dict:
    """``in_fov``: the mapper's own ``in_field_of_view`` per line (lines out of view are kept, not observed)."""
    if in_fov is None:
        in_fov = np.ones(len(t_ns), bool)
    if len(t_ns) == 0:
        return {"rows": [], "per_line": {}}
    near = conductors.nearest(pos_gz)
    cosang = np.abs(np.einsum("ij,ij->i", dir_gz, near.direction))
    angle = np.degrees(np.arccos(np.clip(cosang, 0.0, 1.0)))
    rows = [{"t_ns": int(t), "line_id": int(i), "conductor": conductors.ids[int(c)], "distance_m": float(d),
             "lateral_m": float(l), "vertical_m": float(v), "direction_error_deg": float(a), "in_fov": bool(f)}
            for t, i, c, d, l, v, a, f in zip(t_ns, ids, near.conductor, near.distance, near.lateral, near.vertical,
                                              angle, in_fov)]
    per_line = {}
    for line_id in np.unique(ids):
        sel = ids == line_id
        cond, counts = np.unique(near.conductor[sel], return_counts=True)
        per_line[int(line_id)] = {
            "messages": int(sel.sum()),
            "first_s": None, "last_s": None,
            "conductor": conductors.ids[int(cond[np.argmax(counts)])],
            "distance_median_m": round(float(np.median(near.distance[sel])), 3),
            "distance_p95_m": round(float(np.percentile(near.distance[sel], 95)), 3),
            "lateral_median_m": round(float(np.median(near.lateral[sel])), 3),
            "vertical_median_m": round(float(np.median(near.vertical[sel])), 3),
            "direction_error_median_deg": round(float(np.median(angle[sel])), 2),
            "in_fov_fraction": round(float(np.mean(in_fov[sel])), 3),
            "distance_median_in_fov_m": round(float(np.median(near.distance[sel & in_fov])), 3)
            if np.any(sel & in_fov) else None,
            "t_first_ns": int(t_ns[sel].min()), "t_last_ns": int(t_ns[sel].max()),
        }
    fov = in_fov.astype(bool)
    overall = {"messages": int(len(t_ns)), "in_fov_messages": int(fov.sum()),
               "distance_median_m": round(float(np.median(near.distance)), 3),
               "distance_median_in_fov_m": round(float(np.median(near.distance[fov])), 3) if fov.any() else None,
               "distance_p90_in_fov_m": round(float(np.percentile(near.distance[fov], 90)), 3) if fov.any() else None,
               "distance_median_out_of_fov_m": round(float(np.median(near.distance[~fov])), 3) if (~fov).any() else None}
    return {"rows": rows, "per_line": per_line, "overall": overall}


def duplicates_and_misses(t_ns: np.ndarray, pos_gz: np.ndarray, conductors: ConductorSet,
                          radar_t_ns: np.ndarray, radar_gz: np.ndarray, *, gate_m: float = 0.75,
                          radar_gate_m: float = 0.3, window_ns: int = 500_000_000) -> dict:
    out = {"messages": 0, "duplicate_messages": 0, "ghost_lines": 0, "missed": {}, "seen_by_radar": {},
           "duplicates": {}, "timeline": []}
    if len(t_ns) == 0:
        return out
    near = conductors.nearest(pos_gz)
    radar_near = conductors.nearest(radar_gz) if len(radar_gz) else None
    order = np.argsort(radar_t_ns) if len(radar_t_ns) else np.zeros(0, int)
    rt = np.asarray(radar_t_ns)[order]
    for t in np.unique(t_ns):
        sel = t_ns == t
        out["messages"] += 1
        matched = near.conductor[sel][near.distance[sel] < gate_m]
        ghosts = int(np.sum(near.distance[sel] >= gate_m))
        out["ghost_lines"] += ghosts
        conds, counts = np.unique(matched, return_counts=True)
        dup = [conductors.ids[int(c)] for c, n in zip(conds, counts) if n > 1]
        if dup:
            out["duplicate_messages"] += 1
            for name in dup:
                out["duplicates"][name] = out["duplicates"].get(name, 0) + 1
        seen = set()
        if radar_near is not None:
            lo, hi = np.searchsorted(rt, t - window_ns), np.searchsorted(rt, t + window_ns)
            window = order[lo:hi]
            close = radar_near.distance[window] < radar_gate_m
            seen = {int(c) for c in np.unique(radar_near.conductor[window][close])}
        missed = sorted(conductors.ids[c] for c in seen - set(int(c) for c in conds))
        for c in seen:
            out["seen_by_radar"][conductors.ids[c]] = out["seen_by_radar"].get(conductors.ids[c], 0) + 1
        for name in missed:
            out["missed"][name] = out["missed"].get(name, 0) + 1
        out["timeline"].append({"t_ns": int(t), "lines": int(sel.sum()),
                                "matched": sorted(conductors.ids[int(c)] for c in conds),
                                "duplicates": dup, "ghosts": ghosts, "missed": missed})
    return out


def final_hover(traj: Trajectory, conductors: ConductorSet, *, max_speed: float = 0.15, min_s: float = 4.0,
                planned_below_m: float = 1.5, gripper_offset_z_m: float = 0.0) -> dict | None:
    """The last steady airborne hover with a conductor above the aircraft."""
    speed = np.linalg.norm(traj.velocity, axis=1)
    airborne = ~traj.landed if np.any(traj.landed) else traj.position[:, 2] > traj.position[:, 2].min() + 1.0
    steady = (speed < max_speed) & airborne
    idx = np.nonzero(steady)[0]
    if len(idx) == 0:
        return None
    breaks = np.nonzero(np.diff(idx) > 5)[0]
    segments = [s for s in np.split(idx, breaks + 1)
                if (traj.t_ns[s[-1]] - traj.t_ns[s[0]]) / 1e9 >= min_s]
    for seg in reversed(segments):
        pos = traj.position[seg]
        near = conductors.nearest(pos)
        above = near.vertical < 0  # the aircraft is below the conductor
        if not np.all(above[len(above) // 2:]):
            continue
        cond = int(np.bincount(near.conductor).argmax())
        sel = near.conductor == cond
        below = -near.vertical[sel]
        lateral = near.lateral[sel]
        _, rot = traj.at(traj.t_ns[seg][sel])
        gripper = pos[sel] + np.einsum("nij,j->ni", rot, np.array([0.0, 0.0, gripper_offset_z_m]))
        g_near = conductors.nearest(gripper)
        return {
            "conductor": conductors.ids[cond],
            "t_start_ns": int(traj.t_ns[seg[0]]), "t_end_ns": int(traj.t_ns[seg[-1]]),
            "duration_s": round((traj.t_ns[seg[-1]] - traj.t_ns[seg[0]]) / 1e9, 1),
            "below_m_median": round(float(np.median(below)), 3), "below_m_sigma": round(float(np.std(below)), 3),
            "distance_m_median": round(float(np.median(near.distance[sel])), 3),
            "lateral_m_median": round(float(np.median(lateral)), 3),
            "planned_below_m": planned_below_m,
            "below_error_m": round(float(np.median(below) - planned_below_m), 3),
            "gripper_below_m_median": round(float(np.median(-g_near.vertical)), 3),
            "position_gazebo_median": [round(float(v), 3) for v in np.median(pos, axis=0)],
        }
    return None


def read_timeline(flight: Path) -> list[dict]:
    path = Path(flight) / "timeline.jsonl"
    events = []
    if path.is_file():
        for line in path.read_text().splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
    return events


def line_direction(quat: np.ndarray) -> np.ndarray:
    """A SingleLine pose's direction: its x axis."""
    return rotations.quat_to_matrix(quat)[..., :, 0]
