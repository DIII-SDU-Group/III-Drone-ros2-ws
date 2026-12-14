"""The aircraft's trajectory from a flight's PX4 topics, in the Gazebo world.

Source: ``/fmu/out/vehicle_local_position`` (NED about the EKF origin,
``ref_lat/ref_lon/ref_alt`` per sample) and ``/fmu/out/vehicle_attitude``
(FRD body -> NED, its yaw fused from the dual-RTK GNSS heading). Every sample
is placed through its own origin, so an origin change inside a bag is
handled. PX4 times (us since PX4 boot) are mapped to ROS time with the median
offset between the bag's receive time and the sample time.

Frames of the result: Gazebo world (ENU) for positions, the body as III's
``drone`` frame (FLU) for orientations.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import bagio, geo, rotations

LOCAL_POSITION = "/fmu/out/vehicle_local_position"
ATTITUDE = "/fmu/out/vehicle_attitude"
LAND_DETECTED = "/fmu/out/vehicle_land_detected"
GPS = "/fmu/out/vehicle_gps_position"
FLIP = np.diag([1.0, -1.0, -1.0])  # NED <-> NWU and FRD <-> FLU


@dataclass
class Px4Samples:
    """Raw PX4 samples of one flight (numpy arrays)."""

    t_px4_us: np.ndarray
    recv_ns: np.ndarray
    ned: np.ndarray
    vel_ned: np.ndarray
    ref: np.ndarray  # (n, 4): ref_timestamp, ref_lat, ref_lon, ref_alt
    xy_valid: np.ndarray
    z_valid: np.ndarray
    global_valid: np.ndarray
    att_t_px4_us: np.ndarray
    att_q: np.ndarray  # (m, 4) FRD -> NED
    landed_t_px4_us: np.ndarray = field(default_factory=lambda: np.zeros(0))
    landed: np.ndarray = field(default_factory=lambda: np.zeros(0, bool))
    gps: dict = field(default_factory=dict)


def read_px4(flight: Path) -> Px4Samples:
    lp, att, land, gps = [], [], [], []
    for m in bagio.read(flight, [LOCAL_POSITION, ATTITUDE, LAND_DETECTED, GPS]):
        msg = m.msg
        if m.topic == LOCAL_POSITION:
            lp.append((msg.timestamp_sample or msg.timestamp, m.recv_ns, msg.x, msg.y, msg.z, msg.vx, msg.vy, msg.vz,
                       msg.ref_timestamp, msg.ref_lat, msg.ref_lon, msg.ref_alt,
                       msg.xy_valid, msg.z_valid, msg.xy_global and msg.z_global))
        elif m.topic == ATTITUDE:
            att.append((msg.timestamp_sample or msg.timestamp, *msg.q))
        elif m.topic == LAND_DETECTED:
            land.append((msg.timestamp, msg.landed))
        elif m.topic == GPS:
            gps.append((msg.timestamp, m.recv_ns, msg.latitude_deg, msg.longitude_deg, msg.altitude_msl_m,
                        msg.altitude_ellipsoid_m, msg.fix_type, msg.eph, msg.epv, msg.heading))
    if not lp:
        raise ValueError(f"{flight}: no {LOCAL_POSITION} in the bag")
    a = np.array(lp, dtype=float)
    b = np.array(att, dtype=float) if att else np.zeros((0, 5))
    g = np.array(gps, dtype=float) if gps else np.zeros((0, 10))
    l = np.array(land, dtype=float) if land else np.zeros((0, 2))
    return Px4Samples(
        t_px4_us=a[:, 0], recv_ns=a[:, 1].astype(np.int64), ned=a[:, 2:5], vel_ned=a[:, 5:8], ref=a[:, 8:12],
        xy_valid=a[:, 12] > 0, z_valid=a[:, 13] > 0, global_valid=a[:, 14] > 0,
        att_t_px4_us=b[:, 0], att_q=b[:, 1:5],
        landed_t_px4_us=l[:, 0], landed=l[:, 1] > 0,
        gps={"t_px4_us": g[:, 0], "recv_ns": g[:, 1], "lat": g[:, 2], "lon": g[:, 3], "alt_msl": g[:, 4],
             "alt_ellipsoid": g[:, 5], "fix_type": g[:, 6], "eph": g[:, 7], "epv": g[:, 8], "heading": g[:, 9]},
    )


@dataclass
class Trajectory:
    """Aircraft poses in the Gazebo world, on ROS time."""

    t_ns: np.ndarray
    position: np.ndarray        # (n, 3) Gazebo world
    quat: np.ndarray            # (n, 4) drone (FLU) -> Gazebo world, w x y z
    position_world: np.ndarray  # (n, 3) III world (NWU about that sample's origin)
    origin_index: np.ndarray    # (n,) index into origins
    origins: list[geo.Px4Origin]
    velocity: np.ndarray        # (n, 3) Gazebo world
    landed: np.ndarray          # (n,) PX4 land detector (False where unknown)
    px4_to_ros_offset_ns: int
    vertical_offset_m: float
    horizontal_offset_m: np.ndarray

    def at(self, t_ns) -> tuple[np.ndarray, np.ndarray]:
        """Position and rotation matrix (drone -> Gazebo) at ROS times (interpolated)."""
        t = np.atleast_1d(np.asarray(t_ns, dtype=np.int64))
        i = np.clip(np.searchsorted(self.t_ns, t) - 1, 0, len(self.t_ns) - 2)
        span = (self.t_ns[i + 1] - self.t_ns[i]).astype(float)
        f = np.clip((t - self.t_ns[i]) / np.where(span > 0, span, 1.0), 0.0, 1.0)
        pos = self.position[i] + f[:, None] * (self.position[i + 1] - self.position[i])
        q = rotations.slerp(self.quat[i], self.quat[i + 1], f)
        return pos, rotations.quat_to_matrix(q)

    def covers(self, t_ns) -> np.ndarray:
        t = np.asarray(t_ns)
        return (t >= self.t_ns[0]) & (t <= self.t_ns[-1])


def px4_to_ros_offset_ns(samples: Px4Samples) -> int:
    return int(np.median(samples.recv_ns - (samples.t_px4_us * 1000.0).astype(np.int64)))


def build(samples: Px4Samples, frame: geo.GazeboFrame, *, vertical_offset_m: float = 0.0,
          horizontal_offset_m=(0.0, 0.0)) -> Trajectory:
    ok = samples.xy_valid & samples.z_valid & samples.global_valid & (samples.ref[:, 0] > 0)
    if not np.any(ok):
        raise ValueError("no vehicle_local_position sample with a valid global origin")
    t_us = samples.t_px4_us[ok]
    ned = samples.ned[ok]
    vel = samples.vel_ned[ok]
    refs = samples.ref[ok]
    offset = px4_to_ros_offset_ns(samples)
    t_ns = (t_us * 1000.0).astype(np.int64) + offset

    keys, origin_index = np.unique(refs, axis=0, return_inverse=True)
    origin_index = origin_index.reshape(-1)
    origins = [geo.Px4Origin(int(k[0]), float(k[1]), float(k[2]), float(k[3])) for k in keys]
    horizontal = np.array([horizontal_offset_m[0], horizontal_offset_m[1], 0.0])
    position = np.empty_like(ned)
    position_world = geo.ned_to_nwu(ned)
    rot_by_origin = []
    for k, origin in enumerate(origins):
        sel = origin_index == k
        position[sel] = geo.px4_ned_to_gazebo(ned[sel], origin, frame, vertical_offset_m) + horizontal
        r, _ = geo.world_to_gazebo_transform(origin, frame, vertical_offset_m)
        rot_by_origin.append(r)

    # Attitude at the pose times (slerp), FRD->NED -> FLU->NWU -> FLU->Gazebo.
    if len(samples.att_t_px4_us) >= 2:
        order = np.argsort(samples.att_t_px4_us)
        at, aq = samples.att_t_px4_us[order], samples.att_q[order]
        j = np.clip(np.searchsorted(at, t_us) - 1, 0, len(at) - 2)
        span = at[j + 1] - at[j]
        f = np.clip((t_us - at[j]) / np.where(span > 0, span, 1.0), 0.0, 1.0)
        q_ned_frd = rotations.slerp(aq[j], aq[j + 1], f)
    else:
        q_ned_frd = np.tile([1.0, 0.0, 0.0, 0.0], (len(t_us), 1))
    r_ned_frd = rotations.quat_to_matrix(q_ned_frd)
    r_nwu_flu = FLIP @ r_ned_frd @ FLIP
    r_gz = np.empty_like(r_nwu_flu)
    velocity = np.empty_like(vel)
    for k in range(len(origins)):
        sel = origin_index == k
        r_gz[sel] = rot_by_origin[k] @ r_nwu_flu[sel]
        velocity[sel] = geo.ned_to_nwu(vel[sel]) @ rot_by_origin[k].T

    landed = np.zeros(len(t_us), bool)
    if len(samples.landed_t_px4_us):
        order = np.argsort(samples.landed_t_px4_us)
        idx = np.searchsorted(samples.landed_t_px4_us[order], t_us) - 1
        valid = idx >= 0
        landed[valid] = samples.landed[order][idx[valid]]

    order = np.argsort(t_ns, kind="stable")
    return Trajectory(t_ns[order], position[order], rotations.matrix_to_quat(r_gz[order]), position_world[order],
                      origin_index[order], origins, velocity[order], landed[order], offset, float(vertical_offset_m),
                      horizontal)
