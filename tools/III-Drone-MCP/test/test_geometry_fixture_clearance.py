"""The deploy workflow's over-corridor staging fixture clears the cable-aware clearance.

W7 n48-tf 2026-12-11: recorded 2.0 m above the top conductor, pos_over_corridor sat on the 2.0 m
cable-aware clearance (1.995 m in one run's stored overview). The target clearance precheck then
refused the cable-aware flight, and the workflow's plain FlyToPosition fallback climbed through
the conductor corridor and failed.
"""
import json
import math
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[1] / "config" / "hca_full_pylon_setup_geometry.json"
CABLE_AWARE_CLEARANCE_M = 2.0  # /control/trajectory_generator/cable_aware_clearance_m (sim)
# Against the ground truth: the stored overview put conductor 1 0.28 m nearer than the truth
# (1.995 m against 2.32 m from the recorded position), and the live mapping of the fixture adds
# some more; 0.5 m keeps the precheck passing.
MARGIN_M = 0.5


def _segment_distance(p, a, b):
    ab = [b[i] - a[i] for i in range(3)]
    ap = [p[i] - a[i] for i in range(3)]
    length2 = sum(c * c for c in ab)
    t = 0.0 if length2 == 0.0 else max(0.0, min(1.0, sum(ap[i] * ab[i] for i in range(3)) / length2))
    closest = [a[i] + t * ab[i] for i in range(3)]
    return math.dist(p, closest)


def _conductor_distance(point, conductor):
    samples = [(s["x"], s["y"], s["z"]) for s in conductor["samples"]]
    return min(_segment_distance(point, a, b) for a, b in zip(samples, samples[1:]))


def test_the_over_corridor_staging_position_clears_every_conductor_with_a_margin():
    geometry = json.loads(CONFIG.read_text(encoding="utf-8"))
    position = next(p for p in geometry["demo_overview_positions"] if p["id"] == "pos_over_corridor")
    point = (position["pose"]["x"], position["pose"]["y"], position["pose"]["z"])
    conductors = geometry["ground_truth"]["powerlines"]["conductors"]
    nearest = min(_conductor_distance(point, conductor) for conductor in conductors)
    assert nearest >= CABLE_AWARE_CLEARANCE_M + MARGIN_M, nearest
