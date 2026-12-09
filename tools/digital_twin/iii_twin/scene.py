"""One flight placed in the SIM world, ready to replay (RViz twin, Gazebo replay).

Everything is converted into the Gazebo world once, with the site
calibration (``deployment/sites/<site>/calibration.yaml``) when it applies to
the flight's profile, else with this flight's own estimate (``twin analyze``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import yaml

from . import analyze, calibrate, metrics, perception, rotations, site as site_mod, trajectory
from .conductors import ConductorSet


@dataclass
class Scene:
    flight: analyze.Flight
    site: site_mod.Site
    conductors: ConductorSet
    traj: trajectory.Trajectory
    radar_t: np.ndarray
    radar_gz: np.ndarray
    radar_distance: np.ndarray
    mapper_t: np.ndarray
    mapper_gz: np.ndarray
    line_t: np.ndarray
    line_id: np.ndarray
    line_gz: np.ndarray
    line_dir_gz: np.ndarray
    line_error: np.ndarray
    line_conductor: list[str]
    pl_dir: list[tuple[int, np.ndarray]]
    overview_gz: np.ndarray
    pylon_captures_gz: np.ndarray
    mount: tuple[np.ndarray, np.ndarray] | None
    events: list[tuple[int, str]]
    calibration: dict = field(default_factory=dict)

    @property
    def t0(self) -> int:
        return int(self.traj.t_ns[0])

    @property
    def t1(self) -> int:
        return int(self.traj.t_ns[-1])


def _mount_from_calibration(cal: dict) -> tuple[np.ndarray, np.ndarray] | None:
    values = (cal.get("radar_mount") or {}).get("config_xyz_yaw_pitch_roll")
    if not values:
        return None
    x, y, z, yaw, pitch, roll = values
    return np.array([x, y, z]), rotations.rpy_to_matrix(roll, pitch, yaw)


def load(flight_name: str, *, standing_height_m=None, vertical_offset_m=None, horizontal_offset_m=None,
         radar_mount: str = "bag", overviews: Path | None = None) -> Scene:
    path = analyze.resolve_flight(flight_name)
    flight = analyze.Flight.open(path)
    site = site_mod.load()
    alignment = site_mod.apply_shared_truth(site)
    conductors = ConductorSet.from_site(site)
    cal = site_mod.read_calibration(site.name)
    applies = flight.profile in cal.get("applies_to", [])
    samples = trajectory.read_px4(path)
    field_shift = site_mod.field_shift_gazebo_xy(alignment, flight.profile)
    if vertical_offset_m is None:
        if applies and cal.get("vertical_offset_m", {}).get("value") is not None:
            vertical_offset_m = cal["vertical_offset_m"]["value"]
        else:
            standing = standing_height_m if standing_height_m is not None else \
                analyze.DEFAULT_STANDING_HEIGHT_M.get(flight.profile, 0.2)
            traj0 = trajectory.build(samples, site.frame, horizontal_offset_m=field_shift)
            est, _ = calibrate.vertical_from_ground(traj0, site, standing)
            vertical_offset_m = est.value if np.isfinite(est.value) else 0.0
    if horizontal_offset_m is None:
        h = cal.get("horizontal_offset_gazebo_xy_m") if applies else None
        horizontal_offset_m = h if h else field_shift
    traj = trajectory.build(samples, site.frame, vertical_offset_m=vertical_offset_m,
                            horizontal_offset_m=horizontal_offset_m)
    per = perception.read(path)
    mount = per.static_tf.get(("drone", "mmwave"))
    if radar_mount == "calibrated" and _mount_from_calibration(cal) is not None:
        mount = _mount_from_calibration(cal)
    radar_t = np.zeros(0, np.int64)
    radar_gz = np.zeros((0, 3))
    if len(per.radar.points) and mount is not None:
        radar_t = per.radar.point_times()
        inside = traj.covers(radar_t)
        radar_t = radar_t[inside]
        radar_gz = perception.radar_to_gazebo(per.radar.points[inside], radar_t, traj, mount)
    mapper_t = per.mapper_points.point_times()
    mapper_gz = np.zeros((0, 3))
    if len(mapper_t):
        inside = traj.covers(mapper_t)
        frames = np.array(per.mapper_points.frame)[per.mapper_points.scan[inside]]
        mapper_t = mapper_t[inside]
        mapper_gz = perception.to_gazebo(per.mapper_points.points[inside], frames, mapper_t, traj, site.frame,
                                         per.static_tf)
    lines = per.lines
    ok = traj.covers(lines.t_ns)
    frames = np.array(lines.frame)[ok]
    line_gz = perception.to_gazebo(lines.position[ok], frames, lines.t_ns[ok], traj, site.frame, per.static_tf)
    line_dir = perception.directions_to_gazebo(metrics.line_direction(lines.quat[ok]), frames, lines.t_ns[ok], traj,
                                               site.frame, per.static_tf) if ok.any() else np.zeros((0, 3))
    near = conductors.nearest(line_gz) if len(line_gz) else None
    pl_dir = []
    for t, frame_id, _pos, q in per.pl_dir:
        if traj.covers(np.array([t]))[0]:
            d = perception.directions_to_gazebo(metrics.line_direction(q[None]), frame_id or "drone",
                                                np.array([t]), traj, site.frame, per.static_tf)[0]
            pl_dir.append((t, d))
    overview_gz = np.zeros((0, 3))
    pylons_gz = np.zeros((0, 3))
    overview_dir = overviews or _default_overviews(path)
    if overview_dir is not None:
        overview_gz = analyze.overview_file_points(overview_dir, site, traj)
        pylon_file = overview_dir / "pylon_overview.yaml"
        if pylon_file.is_file():
            data = yaml.safe_load(pylon_file.read_text())
            pts = [(p["position"]["latitude_deg"], p["position"]["longitude_deg"], p["position"]["altitude_m"])
                   for p in data.get("pylons", [])]
            if pts:
                lat, lon, alt = np.array(pts).T
                pylons_gz = site.frame.from_geodetic(lat, lon, alt + traj.vertical_offset_m)
                pylons_gz[:, :2] += traj.horizontal_offset_m[:2]
    events = []
    for e in metrics.read_timeline(path):
        stamp = e.get("t")
        if not stamp:
            continue
        from datetime import datetime
        t = int(datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() * 1e9)
        label = e.get("event", "")
        detail = e.get("mission_id") or e.get("mode") or e.get("detail") or ""
        events.append((t, f"{label} {detail}".strip()[:80]))
    radar_distance = conductors.nearest(radar_gz).distance if len(radar_gz) else np.zeros(0)
    return Scene(flight, site, conductors, traj, radar_t, radar_gz, radar_distance, mapper_t, mapper_gz,
                 lines.t_ns[ok], lines.id[ok], line_gz, line_dir,
                 near.distance if near is not None else np.zeros(0),
                 [conductors.ids[int(c)] for c in near.conductor] if near is not None else [],
                 pl_dir, overview_gz, pylons_gz, mount, sorted(events),
                 {"vertical_offset_m": float(traj.vertical_offset_m),
                  "horizontal_offset_gazebo_xy_m": [float(v) for v in traj.horizontal_offset_m[:2]],
                  "radar_mount": radar_mount, "site_calibration_applied": applies})


def _default_overviews(flight_path: Path) -> Path | None:
    for candidate in (flight_path / "overviews", flight_path.parent.parent / "overviews",
                      Path.home() / "iii-flight-data" / f"overviews-{flight_path.parent.name}"):
        if (candidate / "powerline_overview.yaml").is_file():
            return candidate
    return None
