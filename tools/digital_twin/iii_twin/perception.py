"""The flight's perception and its static transforms, read from the bag.

Topics (any may be missing):

- ``/sensor/mmwave/points``: radar returns (PointCloud2, mmwave frame);
- ``/perception/pl_mapper/points_est``: the mapper's line points (PointCloud2);
- ``/perception/pl_mapper/powerline``: the mapper's lines (``Powerline``:
  ``SingleLine`` id, pose, ``in_field_of_view``);
- ``/perception/pl_dir_computer/powerline_direction_pose``: the line direction;
- ``/mission/powerline_overview_provider/stored_powerline_points`` and
  ``.../world_origin``: the stored overview, as the provider projects it;
- ``/tf_static``: ``drone -> mmwave`` (and the other mounts) used in flight.

Frames: ``world`` (III world, NWU about PX4's EKF origin at that time) and
``drone`` are converted to the Gazebo world through the trajectory;
``mmwave`` points stay in the radar frame (the calibration needs them raw).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import bagio, geo, rotations
from .trajectory import Trajectory

RADAR = "/sensor/mmwave/points"
MAPPER_POINTS = "/perception/pl_mapper/points_est"
MAPPER_LINES = "/perception/pl_mapper/powerline"
LEGACY_LINES = "/powerline"
PL_DIR = "/perception/pl_dir_computer/powerline_direction_pose"
OVERVIEW_POINTS = "/mission/powerline_overview_provider/stored_powerline_points"
OVERVIEW_ORIGIN = "/mission/powerline_overview_provider/world_origin"
TF_STATIC = "/tf_static"
CAMERA_TOPICS_HINT = ("image", "camera")


@dataclass
class Scans:
    """Point clouds: one row per point with its scan index and stamp."""

    t_ns: np.ndarray        # (scans,)
    frame: list[str]
    points: np.ndarray      # (n, 3) in the message frame
    scan: np.ndarray        # (n,) scan index
    extra: dict = field(default_factory=dict)  # per-point fields (intensity, snr, ...)

    @classmethod
    def empty(cls) -> "Scans":
        return cls(np.zeros(0, np.int64), [], np.zeros((0, 3)), np.zeros(0, int))

    def point_times(self) -> np.ndarray:
        return self.t_ns[self.scan] if len(self.scan) else np.zeros(0, np.int64)


@dataclass
class Lines:
    """The mapper's lines: one row per line per message."""

    t_ns: np.ndarray
    id: np.ndarray
    frame: list[str]
    position: np.ndarray    # (n, 3) message frame
    quat: np.ndarray        # (n, 4) w x y z, message frame
    in_fov: np.ndarray


@dataclass
class Perception:
    radar: Scans
    mapper_points: Scans
    lines: Lines
    pl_dir: list[tuple[int, str, np.ndarray, np.ndarray]]
    overview: Scans
    overview_origins: list[tuple[int, geo.Px4Origin]]
    static_tf: dict[tuple[str, str], tuple[np.ndarray, np.ndarray]]  # (parent, child) -> (t, R)
    topic_names: list[str]


def _stamp_ns(stamp, fallback: int) -> int:
    ns = int(stamp.sec) * 1_000_000_000 + int(stamp.nanosec)
    return ns if ns > 0 else fallback


def _cloud(msg) -> tuple[np.ndarray, dict]:
    from sensor_msgs_py import point_cloud2

    names = [f.name for f in msg.fields]
    if not {"x", "y", "z"} <= set(names) or msg.width * msg.height == 0:
        return np.zeros((0, 3)), {}
    data = point_cloud2.read_points(msg, field_names=names, skip_nans=True)
    xyz = np.stack([np.asarray(data["x"], float), np.asarray(data["y"], float), np.asarray(data["z"], float)], axis=1)
    extra = {n: np.asarray(data[n], float) for n in names if n not in ("x", "y", "z")}
    return xyz, extra


def read(flight: Path, *, with_radar: bool = True) -> Perception:
    wanted = [MAPPER_POINTS, MAPPER_LINES, LEGACY_LINES, PL_DIR, OVERVIEW_POINTS, OVERVIEW_ORIGIN, TF_STATIC]
    if with_radar:
        wanted.append(RADAR)
    clouds: dict[str, list] = {RADAR: [], MAPPER_POINTS: [], OVERVIEW_POINTS: []}
    last_overview: dict = {}
    lines, pl_dir, origins = [], [], []
    static_tf: dict = {}
    for m in bagio.read(flight, wanted):
        msg = m.msg
        if m.topic in (RADAR, MAPPER_POINTS):
            xyz, extra = _cloud(msg)
            clouds[m.topic].append((_stamp_ns(msg.header.stamp, m.recv_ns), msg.header.frame_id, xyz, extra))
        elif m.topic == OVERVIEW_POINTS:
            # The provider republishes the same overview: keep each distinct one.
            xyz, _ = _cloud(msg)
            key = (msg.header.frame_id, xyz.shape, round(float(xyz.sum()), 4) if len(xyz) else 0.0)
            if last_overview.get("key") != key:
                last_overview["key"] = key
                clouds[OVERVIEW_POINTS].append((_stamp_ns(msg.header.stamp, m.recv_ns), msg.header.frame_id, xyz, {}))
        elif m.topic in (MAPPER_LINES, LEGACY_LINES):
            t = _stamp_ns(msg.stamp, m.recv_ns)
            for line in msg.lines:
                p, q = line.pose.position, line.pose.orientation
                lines.append((t, line.id, line.header.frame_id or "world", (p.x, p.y, p.z), (q.w, q.x, q.y, q.z),
                              bool(line.in_field_of_view), m.topic))
        elif m.topic == PL_DIR:
            p, q = msg.pose.position, msg.pose.orientation
            pl_dir.append((_stamp_ns(msg.header.stamp, m.recv_ns), msg.header.frame_id,
                           np.array([p.x, p.y, p.z]), np.array([q.w, q.x, q.y, q.z])))
        elif m.topic == OVERVIEW_ORIGIN:
            if msg.valid:
                origin = geo.Px4Origin(int(msg.ref_timestamp), float(msg.ref_lat), float(msg.ref_lon), float(msg.ref_alt))
                if not origins or origins[-1][1] != origin:
                    origins.append((m.recv_ns, origin))
        elif m.topic == TF_STATIC:
            for tf in msg.transforms:
                tr, rq = tf.transform.translation, tf.transform.rotation
                static_tf[(tf.header.frame_id, tf.child_frame_id)] = (
                    np.array([tr.x, tr.y, tr.z]), rotations.quat_to_matrix([rq.w, rq.x, rq.y, rq.z]))

    def scans(entries) -> Scans:
        if not entries:
            return Scans.empty()
        pts = [e[2] for e in entries]
        keys = set().union(*(e[3].keys() for e in entries))
        extra = {k: np.concatenate([e[3].get(k, np.full(len(e[2]), np.nan)) for e in entries]) for k in keys}
        return Scans(np.array([e[0] for e in entries], np.int64), [e[1] for e in entries], np.concatenate(pts),
                     np.concatenate([np.full(len(p), i) for i, p in enumerate(pts)]), extra)

    # Prefer the mapper's own topic; the legacy /powerline only when it is all there is.
    if any(l[6] == MAPPER_LINES for l in lines):
        lines = [l for l in lines if l[6] == MAPPER_LINES]
    line_rows = Lines(
        np.array([l[0] for l in lines], np.int64), np.array([l[1] for l in lines], int), [l[2] for l in lines],
        np.array([l[3] for l in lines], float).reshape(-1, 3), np.array([l[4] for l in lines], float).reshape(-1, 4),
        np.array([l[5] for l in lines], bool))
    return Perception(scans(clouds[RADAR]), scans(clouds[MAPPER_POINTS]), line_rows, pl_dir,
                      scans(clouds[OVERVIEW_POINTS]), origins, static_tf, sorted(bagio.topics(flight)))


# ------------------------------------------------------------ frames -> Gazebo


def world_to_gazebo(points: np.ndarray, t_ns: np.ndarray, traj: Trajectory, frame: geo.GazeboFrame) -> np.ndarray:
    """III ``world`` points (NWU about PX4's origin at each time) -> Gazebo world, exactly."""
    points = np.atleast_2d(np.asarray(points, dtype=float))
    t_ns = np.broadcast_to(np.asarray(t_ns, dtype=np.int64), (len(points),))
    idx = np.clip(np.searchsorted(traj.t_ns, t_ns), 0, len(traj.t_ns) - 1)
    which = traj.origin_index[idx]
    out = np.empty_like(points)
    for k, origin in enumerate(traj.origins):
        sel = which == k
        if np.any(sel):
            out[sel] = geo.px4_ned_to_gazebo(geo.nwu_to_ned(points[sel]), origin, frame, traj.vertical_offset_m)
    out[:, :2] += traj.horizontal_offset_m[:2]
    return out


def origin_to_gazebo(points: np.ndarray, origin: geo.Px4Origin, traj: Trajectory, frame: geo.GazeboFrame) -> np.ndarray:
    """III ``world`` points about a given origin (e.g. a stored overview's) -> Gazebo world."""
    out = geo.px4_ned_to_gazebo(geo.nwu_to_ned(np.atleast_2d(points)), origin, frame, traj.vertical_offset_m)
    out[:, :2] += traj.horizontal_offset_m[:2]
    return out


def drone_to_gazebo(points: np.ndarray, t_ns: np.ndarray, traj: Trajectory) -> np.ndarray:
    pos, rot = traj.at(t_ns)
    return np.einsum("nij,nj->ni", rot, np.atleast_2d(points)) + pos


def radar_to_gazebo(points: np.ndarray, t_ns: np.ndarray, traj: Trajectory, mount: tuple[np.ndarray, np.ndarray]):
    """mmwave points -> Gazebo world through a drone->mmwave mount (t, R)."""
    t_dm, r_dm = mount
    in_drone = np.atleast_2d(points) @ r_dm.T + t_dm
    return drone_to_gazebo(in_drone, t_ns, traj)


def to_gazebo(points: np.ndarray, frames: list[str] | str, t_ns: np.ndarray, traj: Trajectory,
              frame: geo.GazeboFrame, static_tf: dict) -> np.ndarray:
    """Points in the stack's frames (world, drone, mmwave) -> Gazebo world."""
    points = np.atleast_2d(np.asarray(points, float))
    frames_arr = np.array([frames] * len(points)) if isinstance(frames, str) else np.asarray(frames)
    t_ns = np.broadcast_to(np.asarray(t_ns, np.int64), (len(points),))
    out = np.full_like(points, np.nan)
    for name in np.unique(frames_arr):
        sel = frames_arr == name
        if name in ("world", ""):
            out[sel] = world_to_gazebo(points[sel], t_ns[sel], traj, frame)
        elif name == "drone":
            out[sel] = drone_to_gazebo(points[sel], t_ns[sel], traj)
        elif ("drone", name) in static_tf:
            out[sel] = radar_to_gazebo(points[sel], t_ns[sel], traj, static_tf[("drone", name)])
    return out


def directions_to_gazebo(directions: np.ndarray, frames, t_ns: np.ndarray, traj: Trajectory,
                         frame: geo.GazeboFrame, static_tf: dict) -> np.ndarray:
    """Unit directions in the stack's frames -> Gazebo world."""
    directions = np.atleast_2d(np.asarray(directions, float))
    frames_arr = np.array([frames] * len(directions)) if isinstance(frames, str) else np.asarray(frames)
    t_ns = np.broadcast_to(np.asarray(t_ns, np.int64), (len(directions),))
    out = np.full_like(directions, np.nan)
    for name in np.unique(frames_arr):
        sel = frames_arr == name
        if name in ("world", ""):
            a, _ = geo.world_to_gazebo_affine(traj.origins[0], frame, traj.vertical_offset_m)
            out[sel] = directions[sel] @ a.T
        else:
            _, rot = traj.at(t_ns[sel])
            d = directions[sel]
            if name != "drone" and ("drone", name) in static_tf:
                d = d @ static_tf[("drone", name)][1].T
            out[sel] = np.einsum("nij,nj->ni", rot, d)
    return out / np.linalg.norm(out, axis=1, keepdims=True)
