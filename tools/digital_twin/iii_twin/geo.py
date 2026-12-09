"""Geodesy for the digital twin.

Frames:

- PX4 local NED about the EKF origin (vehicle_local_position x north, y east,
  z down; ref_lat/ref_lon/ref_alt). PX4 maps it to WGS84 with an azimuthal
  equidistant projection about the origin on a sphere of R = 6371000 m
  (lib/geo MapProjection); altitude is ref_alt - z (AMSL as PX4 reports it).
- III ``world``: the same origin, x north, y west, z up (NWU).
- Gazebo world: ENU about the world SDF's ``spherical_coordinates``
  (heading 0: x east, y north). gz-sim converts through ECEF on the WGS84
  ellipsoid with the elevation as the height of the origin; the same exact
  conversion is used here.

Altitudes: PX4 altitudes are AMSL; Gazebo heights are relative to the
world's ``elevation``. How the two relate at a site is a calibration
(``calibrate.vertical_offset``), not assumed here.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

PX4_EARTH_RADIUS_M = 6371000.0
WGS84_A = 6378137.0
WGS84_F = 1.0 / 298.257223563
WGS84_E2 = WGS84_F * (2.0 - WGS84_F)


# ------------------------------------------------------------ PX4 MapProjection


def px4_reproject(north, east, ref_lat_deg: float, ref_lon_deg: float):
    """PX4 MapProjection::reproject: local north/east (m) -> lat/lon (deg). Vectorized."""
    north = np.asarray(north, dtype=float)
    east = np.asarray(east, dtype=float)
    lat0 = math.radians(ref_lat_deg)
    lon0 = math.radians(ref_lon_deg)
    sin_lat0, cos_lat0 = math.sin(lat0), math.cos(lat0)
    x_rad = north / PX4_EARTH_RADIUS_M
    y_rad = east / PX4_EARTH_RADIUS_M
    c = np.sqrt(x_rad * x_rad + y_rad * y_rad)
    with np.errstate(invalid="ignore", divide="ignore"):
        sin_c, cos_c = np.sin(c), np.cos(c)
        lat = np.where(
            c > 1e-12,
            np.arcsin(cos_c * sin_lat0 + (x_rad * sin_c * cos_lat0) / np.where(c > 1e-12, c, 1.0)),
            lat0,
        )
        lon = np.where(
            c > 1e-12,
            lon0 + np.arctan2(y_rad * sin_c, c * cos_lat0 * cos_c - x_rad * sin_lat0 * sin_c),
            lon0,
        )
    return np.degrees(lat), np.degrees(lon)


def px4_project(lat_deg, lon_deg, ref_lat_deg: float, ref_lon_deg: float):
    """PX4 MapProjection::project: lat/lon (deg) -> local north/east (m). Vectorized."""
    lat = np.radians(np.asarray(lat_deg, dtype=float))
    lon = np.radians(np.asarray(lon_deg, dtype=float))
    lat0 = math.radians(ref_lat_deg)
    lon0 = math.radians(ref_lon_deg)
    sin_lat0, cos_lat0 = math.sin(lat0), math.cos(lat0)
    sin_lat, cos_lat = np.sin(lat), np.cos(lat)
    cos_d_lon = np.cos(lon - lon0)
    arg = np.clip(sin_lat0 * sin_lat + cos_lat0 * cos_lat * cos_d_lon, -1.0, 1.0)
    c = np.arccos(arg)
    with np.errstate(invalid="ignore", divide="ignore"):
        k = np.where(np.abs(c) > 1e-12, c / np.sin(c), 1.0)
    north = k * (cos_lat0 * sin_lat - sin_lat0 * cos_lat * cos_d_lon) * PX4_EARTH_RADIUS_M
    east = k * cos_lat * np.sin(lon - lon0) * PX4_EARTH_RADIUS_M
    return north, east


# ------------------------------------------------------------ WGS84 / ECEF / ENU


def geodetic_to_ecef(lat_deg, lon_deg, h):
    lat = np.radians(np.asarray(lat_deg, dtype=float))
    lon = np.radians(np.asarray(lon_deg, dtype=float))
    h = np.asarray(h, dtype=float)
    n = WGS84_A / np.sqrt(1.0 - WGS84_E2 * np.sin(lat) ** 2)
    x = (n + h) * np.cos(lat) * np.cos(lon)
    y = (n + h) * np.cos(lat) * np.sin(lon)
    z = (n * (1.0 - WGS84_E2) + h) * np.sin(lat)
    return np.stack([x, y, z], axis=-1)


def ecef_to_geodetic(ecef):
    """Bowring/iterative inverse; mm-exact near the surface."""
    ecef = np.asarray(ecef, dtype=float)
    x, y, z = ecef[..., 0], ecef[..., 1], ecef[..., 2]
    lon = np.arctan2(y, x)
    p = np.hypot(x, y)
    lat = np.arctan2(z, p * (1.0 - WGS84_E2))
    h = np.zeros_like(p)
    for _ in range(6):
        n = WGS84_A / np.sqrt(1.0 - WGS84_E2 * np.sin(lat) ** 2)
        h = p / np.cos(lat) - n
        lat = np.arctan2(z, p * (1.0 - WGS84_E2 * n / (n + h)))
    return np.degrees(lat), np.degrees(lon), h


def _enu_rotation(lat0_deg: float, lon0_deg: float) -> np.ndarray:
    lat0, lon0 = math.radians(lat0_deg), math.radians(lon0_deg)
    sl, cl, so, co = math.sin(lat0), math.cos(lat0), math.sin(lon0), math.cos(lon0)
    return np.array([
        [-so, co, 0.0],
        [-sl * co, -sl * so, cl],
        [cl * co, cl * so, sl],
    ])


@dataclass(frozen=True)
class GazeboFrame:
    """A Gazebo world's ``spherical_coordinates`` (heading in degrees, CCW from east)."""

    latitude_deg: float
    longitude_deg: float
    elevation_m: float
    heading_deg: float = 0.0

    def _heading_rotation(self) -> np.ndarray:
        # gz: the world x axis points heading_deg counter-clockwise from east.
        h = math.radians(self.heading_deg)
        c, s = math.cos(h), math.sin(h)
        return np.array([[c, s, 0.0], [-s, c, 0.0], [0.0, 0.0, 1.0]])  # ENU -> world

    def from_geodetic(self, lat_deg, lon_deg, h) -> np.ndarray:
        """WGS84 (h: height in the world's elevation datum) -> Gazebo world xyz."""
        origin = geodetic_to_ecef(self.latitude_deg, self.longitude_deg, self.elevation_m)
        ecef = geodetic_to_ecef(lat_deg, lon_deg, h)
        enu = (ecef - origin) @ _enu_rotation(self.latitude_deg, self.longitude_deg).T
        return enu @ self._heading_rotation().T

    def to_geodetic(self, xyz):
        """Gazebo world xyz -> (lat, lon, h) with h in the world's elevation datum."""
        xyz = np.asarray(xyz, dtype=float)
        enu = xyz @ self._heading_rotation()
        origin = geodetic_to_ecef(self.latitude_deg, self.longitude_deg, self.elevation_m)
        ecef = origin + enu @ _enu_rotation(self.latitude_deg, self.longitude_deg)
        return ecef_to_geodetic(ecef)


# ------------------------------------------------------------ III world (NWU)


def nwu_to_ned(xyz):
    xyz = np.asarray(xyz, dtype=float)
    return xyz * np.array([1.0, -1.0, -1.0])


ned_to_nwu = nwu_to_ned  # its own inverse


@dataclass(frozen=True)
class Px4Origin:
    """PX4's EKF origin (vehicle_local_position ref_*)."""

    ref_timestamp_us: int
    ref_lat_deg: float
    ref_lon_deg: float
    ref_alt_m: float

    def ned_to_geodetic(self, ned):
        """PX4 local NED -> (lat, lon, alt AMSL), as PX4 maps it."""
        ned = np.asarray(ned, dtype=float)
        lat, lon = px4_reproject(ned[..., 0], ned[..., 1], self.ref_lat_deg, self.ref_lon_deg)
        return lat, lon, self.ref_alt_m - ned[..., 2]

    def geodetic_to_ned(self, lat_deg, lon_deg, alt_m):
        north, east = px4_project(lat_deg, lon_deg, self.ref_lat_deg, self.ref_lon_deg)
        return np.stack([north, east, self.ref_alt_m - np.asarray(alt_m, dtype=float)], axis=-1)


def px4_ned_to_gazebo(ned, origin: Px4Origin, frame: GazeboFrame, vertical_offset_m: float = 0.0):
    """PX4 local NED -> Gazebo world xyz. ``vertical_offset_m`` is added to the
    PX4 AMSL altitude to get a height in the world's datum (calibrated)."""
    lat, lon, alt = origin.ned_to_geodetic(ned)
    return frame.from_geodetic(lat, lon, alt + vertical_offset_m)


def rigid_fit(source: np.ndarray, target: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Least-squares rotation R and translation t with target ~ source @ R.T + t (Kabsch)."""
    source = np.asarray(source, dtype=float)
    target = np.asarray(target, dtype=float)
    cs, ct = source.mean(axis=0), target.mean(axis=0)
    h = (source - cs).T @ (target - ct)
    u, _, vt = np.linalg.svd(h)
    d = np.sign(np.linalg.det(vt.T @ u.T))
    r = vt.T @ np.diag([1.0, 1.0, d]) @ u.T
    return r, ct - cs @ r.T


def world_to_gazebo_transform(origin: Px4Origin, frame: GazeboFrame, vertical_offset_m: float = 0.0,
                              extent_m: float = 200.0) -> tuple[np.ndarray, np.ndarray]:
    """The rigid transform closest to III ``world`` (NWU about ``origin``) -> Gazebo world.

    PX4's local frame is metric on a sphere of R = 6371000 m, Gazebo's on the
    WGS84 ellipsoid, so the exact mapping also scales (by M/R north and N/R
    east, about 1.0012 and 1.0034 at 55.5 deg N). A rigid transform is off by
    that scale times the distance from the origin; use ``px4_ned_to_gazebo``
    (or ``world_to_gazebo_affine``) for positions, this for orientations.
    """
    grid = _fit_grid(extent_m)
    target = px4_ned_to_gazebo(nwu_to_ned(grid), origin, frame, vertical_offset_m)
    return rigid_fit(grid, target)


def world_to_gazebo_affine(origin: Px4Origin, frame: GazeboFrame, vertical_offset_m: float = 0.0,
                           extent_m: float = 200.0) -> tuple[np.ndarray, np.ndarray]:
    """The affine map A, t with gazebo ~ world @ A.T + t; within a few millimetres over 200 m (curvature)."""
    grid = _fit_grid(extent_m)
    target = px4_ned_to_gazebo(nwu_to_ned(grid), origin, frame, vertical_offset_m)
    design = np.hstack([grid, np.ones((len(grid), 1))])
    solution, *_ = np.linalg.lstsq(design, target, rcond=None)
    return solution[:3].T, solution[3]


def _fit_grid(extent_m: float) -> np.ndarray:
    return np.array([[x, y, z] for x in (-extent_m, -extent_m / 2, 0.0, extent_m / 2, extent_m)
                     for y in (-extent_m, -extent_m / 2, 0.0, extent_m / 2, extent_m) for z in (-20.0, 0.0, 60.0)])


def sphere_scale(lat_deg: float) -> tuple[float, float]:
    """(north, east) true metres per PX4 local metre at a latitude (M/R, N/R)."""
    lat = math.radians(lat_deg)
    w = math.sqrt(1.0 - WGS84_E2 * math.sin(lat) ** 2)
    n = WGS84_A / w
    m = WGS84_A * (1.0 - WGS84_E2) / w ** 3
    return m / PX4_EARTH_RADIUS_M, n / PX4_EARTH_RADIUS_M
