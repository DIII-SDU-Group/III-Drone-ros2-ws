"""Calibrations of a real flight against the SIM site's truth.

(a) ``vertical_from_ground``: while the aircraft stands on the ground (PX4's
    land detector, or still before the first takeoff) its body origin is
    ``standing_height_m`` above the terrain under it. The offset that maps
    PX4's AMSL altitude to the world's height datum is
    ``terrain + standing_height - z(offset 0)``.
(a') ``vertical_from_conductors``: the stored overview's (or the mapper's)
    conductor heights against the true conductors.
(b) ``horizontal_from_lines``: the horizontal shift that best lays perceived
    conductors onto the true ones. Conductors are nearly parallel, so only
    the component across them is observable; the along-line component is
    reported as unobservable unless pylons constrain it.
(c) ``radar_mount``: the drone->mmwave mount (rotation and translation) by
    robust least squares of the radar's conductor returns against the true
    conductors, with covariance from the Jacobian.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import least_squares

from . import rotations
from .conductors import ConductorSet
from .trajectory import Trajectory


@dataclass
class Estimate:
    value: float
    sigma: float
    n: int
    detail: str = ""

    def as_dict(self) -> dict:
        return {"value": round(float(self.value), 4), "sigma": round(float(self.sigma), 4), "n": int(self.n),
                "detail": self.detail}


def _robust_sigma(values: np.ndarray) -> float:
    if len(values) < 2:
        return float("nan")
    mad = np.median(np.abs(values - np.median(values)))
    return float(1.4826 * mad)


def standing_mask(traj: Trajectory, *, max_speed: float = 0.15) -> np.ndarray:
    speed = np.linalg.norm(traj.velocity, axis=1)
    if np.any(traj.landed):
        return traj.landed & (speed < max_speed)
    # No land detector: still and within 0.3 m of the lowest altitude seen.
    z = traj.position[:, 2]
    return (speed < max_speed) & (z < np.percentile(z, 2) + 0.3)


def vertical_from_ground(traj: Trajectory, site, standing_height_m: float) -> tuple[Estimate, list[dict]]:
    """The vertical offset from every standing segment (takeoff and landing spots)."""
    mask = standing_mask(traj)
    if not np.any(mask):
        return Estimate(float("nan"), float("nan"), 0, "no standing samples"), []
    idx = np.nonzero(mask)[0]
    breaks = np.nonzero(np.diff(idx) > 50)[0]
    segments = np.split(idx, breaks + 1)
    rows, offsets = [], []
    base = traj.vertical_offset_m
    for seg in segments:
        if len(seg) < 20:
            continue
        sub = seg[:: max(1, len(seg) // 200)]
        xy = traj.position[sub, :2]
        terrain = site.terrain_height(xy)
        ok = np.isfinite(terrain)
        if not np.any(ok):
            continue
        # z at offset 0: subtract the offset the trajectory was built with.
        values = terrain[ok] + standing_height_m - (traj.position[sub, 2][ok] - base)
        rows.append({"t_start_ns": int(traj.t_ns[seg[0]]), "t_end_ns": int(traj.t_ns[seg[-1]]),
                     "xy_gazebo": [round(float(v), 3) for v in xy.mean(axis=0)],
                     "terrain_z": round(float(np.median(terrain[ok])), 3),
                     "offset_m": round(float(np.median(values)), 4), "spread_m": round(_robust_sigma(values), 4),
                     "samples": int(ok.sum())})
        offsets.append(np.median(values))
    if not offsets:
        return Estimate(float("nan"), float("nan"), 0, "standing segments outside the terrain mesh"), rows
    offsets = np.array(offsets)
    sigma = max(_robust_sigma(offsets) if len(offsets) > 1 else 0.0, 0.05)  # terrain mesh ~5 cm
    return Estimate(float(np.median(offsets)), sigma, len(offsets),
                    f"{len(offsets)} standing segment(s), standing height {standing_height_m:.3f} m"), rows


def vertical_from_conductors(points_gz: np.ndarray, conductors: ConductorSet, *, gate_m: float = 1.5) -> Estimate:
    """Median vertical residual of perceived conductor points (already in Gazebo with the current offset)."""
    if len(points_gz) == 0:
        return Estimate(float("nan"), float("nan"), 0, "no points")
    near = conductors.nearest(points_gz)
    ok = near.distance < gate_m
    if not np.any(ok):
        return Estimate(float("nan"), float("nan"), 0, f"no point within {gate_m} m of a conductor")
    v = -near.vertical[ok]  # the correction to add
    return Estimate(float(np.median(v)), _robust_sigma(v) / np.sqrt(max(ok.sum(), 1)), int(ok.sum()),
                    f"{ok.sum()} points within {gate_m} m")


def horizontal_from_lines(points_gz: np.ndarray, conductors: ConductorSet, *, gate_m: float = 1.5) -> dict:
    """The horizontal shift across the conductors (and its direction)."""
    if len(points_gz) == 0:
        return {"value_m": None, "detail": "no points"}
    near = conductors.nearest(points_gz)
    ok = near.distance < gate_m
    if not np.any(ok):
        return {"value_m": None, "detail": f"no point within {gate_m} m"}
    across = -near.lateral[ok]
    direction = near.direction[ok].mean(axis=0)
    direction[2] = 0.0
    direction /= np.linalg.norm(direction)
    normal = np.array([-direction[1], direction[0], 0.0])
    shift = float(np.median(across))
    return {
        "across_m": round(shift, 4), "sigma_m": round(_robust_sigma(across) / np.sqrt(ok.sum()), 4),
        "spread_m": round(_robust_sigma(across), 4), "n": int(ok.sum()),
        "shift_gazebo_xy": [round(float(v), 4) for v in (shift * normal)[:2]],
        "line_direction_gazebo_xy": [round(float(v), 4) for v in direction[:2]],
        "along": "unobservable from the conductors (they are parallel)",
    }


@dataclass
class RadarFlight:
    """One flight's radar returns for the mount fit."""

    name: str
    points_mmwave: np.ndarray
    t_ns: np.ndarray
    traj: Trajectory


@dataclass
class MountResult:
    rotation: np.ndarray
    translation: np.ndarray
    rotation_change_deg: np.ndarray      # rotation vector applied in the mmwave frame (deg)
    sigma_rotation_deg: np.ndarray
    offsets: dict                        # flight -> (across, vertical, sigma_across, sigma_vertical)
    rms_before: float
    rms_after: float
    n: int
    correlation: np.ndarray | None = None
    determined: bool = True

    def config_array(self) -> list[float]:
        """[x, y, z, yaw, pitch, roll] (Core tf.launch.py, R = Rz Ry Rx)."""
        roll, pitch, yaw = rotations.matrix_to_rpy(self.rotation)
        return [float(v) for v in (*self.translation, yaw, pitch, roll)]

    def as_dict(self) -> dict:
        roll, pitch, yaw = rotations.matrix_to_rpy(self.rotation)
        return {
            "determined": self.determined,
            "config_xyz_yaw_pitch_roll": [round(v, 4) for v in self.config_array()],
            "config_degrees": {"yaw": round(float(np.degrees(yaw)), 2), "pitch": round(float(np.degrees(pitch)), 2),
                               "roll": round(float(np.degrees(roll)), 2)},
            "rotation_change_from_bag_deg_rotvec_mmwave": [round(float(v), 3) for v in self.rotation_change_deg],
            "sigma_rotation_deg": [round(float(v), 3) for v in self.sigma_rotation_deg],
            "translation_m (fixed, as measured)": [round(float(v), 4) for v in self.translation],
            "per_flight_session_offset": {k: [round(float(x), 4) for x in v] for k, v in self.offsets.items()},
            "rms_before_m": round(self.rms_before, 4), "rms_after_m": round(self.rms_after, 4), "points": self.n,
            "returns_near_a_conductor": getattr(self, "quality", None),
        }


def radar_mount(flights: list[RadarFlight], conductors: ConductorSet, prior: tuple[np.ndarray, np.ndarray],
                offsets: dict, *, gates=(0.8, 0.5, 0.3), max_points_per_flight: int = 8000,
                seed: int = 0) -> MountResult:
    """The radar's mounting rotation, shared by the flights, with each flight's
    session offset (across, vertical) refitted with it; the lever arm stays as measured.

    ``offsets``: flight name -> (across, vertical) start values.
    """
    t0, r0 = prior
    direction, normal = site_line_frame(conductors)
    n3 = np.array([normal[0], normal[1], 0.0])
    rng = np.random.default_rng(seed)
    prepared = []
    for f in flights:
        keep = f.traj.covers(f.t_ns)
        pts, t = f.points_mmwave[keep], f.t_ns[keep]
        pos, rot = f.traj.at(t)
        prepared.append((f.name, pts, pos, rot))
    names = [p[0] for p in prepared]
    x = np.concatenate([np.zeros(3)] + [np.array(offsets.get(n, (0.0, 0.0)), float) for n in names])

    def world(params, k, pts, pos, rot):
        r = r0 @ rotations.small_rotation(*params[0:3])
        a, v = params[3 + 2 * k], params[4 + 2 * k]
        return np.einsum("nij,nj->ni", rot, pts @ r.T + t0) + pos + a * n3 + np.array([0.0, 0.0, v])

    def rms(params, gate):
        d = np.concatenate([conductors.nearest(world(params, k, p, ps, rs)).distance
                            for k, (_, p, ps, rs) in enumerate(prepared)])
        return float(np.sqrt(np.mean(np.minimum(d, gate) ** 2)))

    def quality(params) -> dict:
        d = np.concatenate([conductors.nearest(world(params, k, p, ps, rs)).distance
                            for k, (_, p, ps, rs) in enumerate(prepared)])
        close = d < 0.3
        return {"within_0.15m": int(np.sum(d < 0.15)), "within_0.3m": int(close.sum()),
                "median_within_0.3m": round(float(np.median(d[close])), 4) if np.any(close) else None}

    quality_before = quality(x)
    rms_before = rms(x, gates[0])
    sol = None
    used_total = 0
    for gate in gates:
        groups = []
        for k, (_, p, ps, rs) in enumerate(prepared):
            near = conductors.nearest(world(x, k, p, ps, rs))
            idx = np.nonzero(near.distance < gate)[0]
            if len(idx) > max_points_per_flight:
                idx = rng.choice(idx, max_points_per_flight, replace=False)
            groups.append((k, idx, near.conductor[idx]))
        used_total = sum(len(g[1]) for g in groups)
        if used_total < 100:
            break

        def residual(params):
            out = []
            for k, idx, cond in groups:
                _, p, ps, rs = prepared[k]
                w = world(params, k, p[idx], ps[idx], rs[idx])
                r = np.empty(len(w))
                for c in np.unique(cond):
                    sel = cond == c
                    r[sel] = conductors.distance_to(w[sel], int(c))
                out.append(r)
            return np.concatenate(out)

        sol = least_squares(residual, x, loss="soft_l1", f_scale=0.05, x_scale="jac")
        x = sol.x
    if sol is None:
        return MountResult(r0, t0, np.zeros(3), np.full(3, np.nan), {}, rms_before, rms_before, 0, None, False)
    res, jac = sol.fun, sol.jac
    s2 = float(np.sum(res ** 2) / max(len(res) - len(x), 1))
    try:
        cov = np.linalg.inv(jac.T @ jac) * s2
    except np.linalg.LinAlgError:
        cov = np.full((len(x), len(x)), np.nan)
    sig = np.sqrt(np.clip(np.diag(cov), 0, None))
    corr = cov / np.outer(sig, sig) if np.all(sig > 0) else None
    change = np.degrees(x[0:3])
    determined = bool(np.all(sig[0:3] < np.radians(1.0)) and np.linalg.norm(change) < 10.0)
    result_offsets = {n: (x[3 + 2 * k], x[4 + 2 * k], sig[3 + 2 * k], sig[4 + 2 * k]) for k, n in enumerate(names)}
    result = MountResult(r0 @ rotations.small_rotation(*x[0:3]), t0, change, np.degrees(sig[0:3]), result_offsets,
                         rms_before, rms(x, gates[0]), used_total, corr, determined)
    result.quality = {"before": quality_before, "after": quality(x)}
    return result


# ------------------------------------------------------------ session offset


@dataclass
class SessionOffset:
    """A shift of every real position onto the site: across the line and up.

    RTK positions are relative to a base that surveys itself in per session,
    so a whole session is shifted by the survey-in error. The conductors
    observe the shift across them and vertically; along them it is
    unobservable (reported as 0).
    """

    across_m: float
    vertical_m: float
    sigma_across_m: float
    sigma_vertical_m: float
    normal_xy: np.ndarray        # unit horizontal normal of the line (Gazebo)
    direction_xy: np.ndarray     # unit horizontal line direction (Gazebo)
    cost_ratio_second_best: float
    n: int
    rms_m: float

    @property
    def gazebo_xyz(self) -> np.ndarray:
        return np.array([*(self.across_m * self.normal_xy), self.vertical_m])

    def as_dict(self) -> dict:
        return {"across_m": round(self.across_m, 4), "sigma_across_m": round(self.sigma_across_m, 4),
                "vertical_m": round(self.vertical_m, 4), "sigma_vertical_m": round(self.sigma_vertical_m, 4),
                "gazebo_xyz_m": [round(float(v), 4) for v in self.gazebo_xyz],
                "line_normal_gazebo_xy": [round(float(v), 4) for v in self.normal_xy],
                "line_direction_gazebo_xy": [round(float(v), 4) for v in self.direction_xy],
                "along_m": "unobservable from the conductors (0 used)",
                "second_best_cost_ratio": round(self.cost_ratio_second_best, 3), "points": self.n,
                "rms_after_m": round(self.rms_m, 4)}


def site_line_frame(conductors: ConductorSet) -> tuple[np.ndarray, np.ndarray]:
    d = (conductors.b - conductors.a).sum(axis=0)
    d[2] = 0.0
    d /= np.linalg.norm(d)
    return d[:2], np.array([-d[1], d[0]])


def session_offset(points_gz: np.ndarray, conductors: ConductorSet, *, span_across=(-8.0, 8.0),
                   span_vertical=(-4.0, 4.0), step=0.1, truncate_m=0.5, max_points=20000, seed=0,
                   start: tuple[float, float] | None = None) -> SessionOffset:
    """``start``: refine from this (across, vertical) instead of the grid's minimum
    (the basin found from a cleaner anchor, e.g. the mapper's lines)."""
    """The cross-section shift that lays perceived conductor points onto the true conductors."""
    pts = np.asarray(points_gz, dtype=float)
    rng = np.random.default_rng(seed)
    if len(pts) > max_points:
        pts = pts[rng.choice(len(pts), max_points, replace=False)]
    direction, normal = site_line_frame(conductors)
    n3 = np.array([normal[0], normal[1], 0.0])
    # Cross-section coordinates: the conductors are close to straight and level
    # over the site, so a coarse grid over (across, vertical) is exact enough to
    # find the basin; least squares refines it.
    coarse = pts[rng.choice(len(pts), min(len(pts), 1500), replace=False)]

    def grid_costs(ga, gv):
        out = np.empty((len(ga), len(gv)))
        for i, a in enumerate(ga):
            for j, v in enumerate(gv):
                d = conductors.nearest(coarse + a * n3 + np.array([0, 0, v])).distance
                out[i, j] = np.sum(np.minimum(d, truncate_m) ** 2)
        return out

    second_ratio = float("nan")
    if start is None:
        grid_a = np.arange(span_across[0], span_across[1] + 1e-9, 0.25)
        grid_v = np.arange(span_vertical[0], span_vertical[1] + 1e-9, 0.25)
        costs = grid_costs(grid_a, grid_v)
        i, j = np.unravel_index(np.argmin(costs), costs.shape)
        aa, vv = np.meshgrid(grid_a, grid_v, indexing="ij")
        far = np.hypot(aa - grid_a[i], vv - grid_v[j]) > 1.0
        if np.any(far) and costs[i, j] > 0:
            second_ratio = float(costs[far].min() / costs[i, j])
        fine_a = np.arange(grid_a[i] - 0.3, grid_a[i] + 0.31, step / 2)
        fine_v = np.arange(grid_v[j] - 0.3, grid_v[j] + 0.31, step / 2)
        fine = grid_costs(fine_a, fine_v)
        fi, fj = np.unravel_index(np.argmin(fine), fine.shape)
        start = (float(fine_a[fi]), float(fine_v[fj]))

    def residual(x):
        d = conductors.nearest(pts + x[0] * n3 + np.array([0, 0, x[1]])).distance
        return np.minimum(d, 2 * truncate_m)

    sol = least_squares(residual, list(start), loss="soft_l1", f_scale=0.05)
    used = sol.fun < truncate_m
    jac = sol.jac[used]
    dof = max(int(used.sum()) - 2, 1)
    s2 = float(np.sum(sol.fun[used] ** 2) / dof)
    try:
        cov = np.linalg.inv(jac.T @ jac) * s2
        sig = np.sqrt(np.clip(np.diag(cov), 0, None))
    except np.linalg.LinAlgError:
        sig = np.array([np.nan, np.nan])
    return SessionOffset(float(sol.x[0]), float(sol.x[1]), float(sig[0]), float(sig[1]), normal, direction,
                         second_ratio, int(used.sum()),
                         float(np.sqrt(np.mean(sol.fun[used] ** 2))) if np.any(used) else float("nan"))
