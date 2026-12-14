"""``twin summary``: the per-flight metrics of analysed flights as one Markdown table."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import site as site_mod


def rows(profile: str = "real") -> list[dict]:
    base = site_mod.workspace_root() / "log" / "twin" / profile
    out = []
    for report in sorted(base.glob("*/report.json")):
        r = json.loads(report.read_text())
        lines = r.get("mapper_lines") or {}
        msgs = np.array([v["messages"] for v in lines.values()]) if lines else np.zeros(0)
        med = np.array([v["distance_median_m"] for v in lines.values()]) if lines else np.zeros(0)
        weighted = float(np.sum(msgs * med) / np.sum(msgs)) if len(msgs) and msgs.sum() else None
        o = r.get("mapper_lines_overall") or {}
        d = r.get("duplicates_and_misses") or {}
        h = r.get("final_hover") or {}
        seen = sum((d.get("seen_by_radar") or {}).values())
        missed = sum((d.get("missed") or {}).values())
        out.append({
            "flight": r["flight"], "missions": ", ".join(r.get("missions") or []) or "-",
            "lines": len(lines), "line_messages": int(msgs.sum()) if len(msgs) else 0,
            "line_error_median_m": o.get("distance_median_m"),
            "line_error_in_fov_m": o.get("distance_median_in_fov_m"),
            "line_error_in_fov_p90_m": o.get("distance_p90_in_fov_m"),
            "in_fov_share": round(o["in_fov_messages"] / o["messages"], 3) if o.get("messages") else None,
            "mapper_messages": d.get("messages"), "duplicate_messages": d.get("duplicate_messages"),
            "ghost_lines": d.get("ghost_lines"),
            "missed_fraction": round(missed / seen, 3) if seen else None,
            "hover_below_m": h.get("below_m_median") if h.get("is_p2_flight") else None,
            "hover_below_ground_datum_m": h.get("below_m_ground_datum") if h.get("is_p2_flight") else None,
            "hover_below_perceived_m": h.get("below_perceived_line_m_median") if h.get("is_p2_flight") else None,
            "hover_lateral_m": h.get("lateral_m_median") if h.get("is_p2_flight") else None,
        })
    return out


def markdown(profile: str = "real") -> str:
    table = ["| flight | missions | line ids | line messages (in view) | error median, all (m) | error in view: median / p90 (m) | duplicate msgs | ghost lines | missed | P2 hover below (m): conductor datum / ground datum / own line | lateral (m) |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows(profile):
        hover = (f"{r['hover_below_m']} / {r['hover_below_ground_datum_m']} / {r['hover_below_perceived_m']}"
                 if r["hover_below_m"] is not None else "-")
        table.append(f"| {r['flight']} | {r['missions']} | {r['lines']} | {r['line_messages']} ({r['in_fov_share']}) | "
                     f"{r['line_error_median_m']} | {r['line_error_in_fov_m']} / {r['line_error_in_fov_p90_m']} | "
                     f"{r['duplicate_messages']} of {r['mapper_messages']} | {r['ghost_lines']} | {r['missed_fraction']} | "
                     f"{hover} | {r['hover_lateral_m'] if r['hover_lateral_m'] is not None else '-'} |")
    return "\n".join(table)


def run(args) -> int:
    print(markdown(args.profile))
    return 0
