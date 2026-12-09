import math

import numpy as np
import pytest

from iii_twin import geo, rotations

FRAME = geo.GazeboFrame(55.47009678, 10.32940528, 16.0, 0.0)


def test_px4_projection_round_trips_and_matches_known_distances():
    north = np.array([0.0, 100.0, -50.0, 1234.5])
    east = np.array([0.0, 0.0, 75.0, -321.0])
    lat, lon = geo.px4_reproject(north, east, 55.47, 10.33)
    n2, e2 = geo.px4_project(lat, lon, 55.47, 10.33)
    assert np.allclose(n2, north, atol=1e-6) and np.allclose(e2, east, atol=1e-6)
    # 100 m north on R = 6371000 m is 100 / R rad of latitude.
    assert lat[1] - 55.47 == pytest.approx(math.degrees(100.0 / 6371000.0), rel=1e-9)


def test_gazebo_frame_round_trips_and_is_enu():
    xyz = np.array([[0.0, 0.0, 0.0], [10.0, 0.0, 0.0], [0.0, 10.0, 0.0], [5.0, -7.0, 12.0]])
    lat, lon, h = FRAME.to_geodetic(xyz)
    back = FRAME.from_geodetic(lat, lon, h)
    assert np.allclose(back, xyz, atol=1e-6)
    assert lon[1] > FRAME.longitude_deg and lat[1] == pytest.approx(FRAME.latitude_deg, abs=1e-8)  # x east
    assert lat[2] > FRAME.latitude_deg  # y north
    assert h[0] == pytest.approx(16.0, abs=1e-6) and h[3] == pytest.approx(28.0, abs=1e-4)


def test_px4_local_metres_are_sphere_metres_scaled_to_the_ellipsoid():
    origin = geo.Px4Origin(1, FRAME.latitude_deg, FRAME.longitude_deg, 16.0)
    north_scale, east_scale = geo.sphere_scale(FRAME.latitude_deg)
    assert north_scale == pytest.approx(1.0012, abs=1e-4) and east_scale == pytest.approx(1.0034, abs=1e-4)
    ned = np.array([[30.0, -40.0, -10.0], [-60.0, 80.0, -2.0], [0.0, 0.0, 0.0]])
    gz = geo.px4_ned_to_gazebo(ned, origin, FRAME)
    expected = np.stack([ned[:, 1] * east_scale, ned[:, 0] * north_scale, -ned[:, 2]], axis=-1)
    assert np.allclose(gz, expected, atol=2e-3)


def test_world_to_gazebo_is_the_nwu_to_enu_axis_swap_plus_the_origin_offset():
    origin = geo.Px4Origin(1, FRAME.latitude_deg + 1e-4, FRAME.longitude_deg - 2e-4, 18.5)
    r, _ = geo.world_to_gazebo_transform(origin, FRAME, vertical_offset_m=-0.3)
    nwu_to_enu = np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    assert np.allclose(r, nwu_to_enu, atol=1e-4)
    a, t = geo.world_to_gazebo_affine(origin, FRAME, vertical_offset_m=-0.3)
    north_scale, east_scale = geo.sphere_scale(FRAME.latitude_deg)
    assert np.allclose(a, nwu_to_enu @ np.diag([north_scale, east_scale, 1.0]), atol=1e-5)
    origin_gz = FRAME.from_geodetic(origin.ref_lat_deg, origin.ref_lon_deg, 18.5 - 0.3)
    assert np.allclose(t, origin_gz, atol=5e-3)
    # The affine fit reproduces the exact mapping.
    pts = np.array([[50.0, -20.0, 8.0], [-80.0, 60.0, 1.0]])
    exact = geo.px4_ned_to_gazebo(geo.nwu_to_ned(pts), origin, FRAME, -0.3)
    assert np.allclose(pts @ a.T + t, exact, atol=5e-3)


def test_rotation_helpers_round_trip():
    r = rotations.rpy_to_matrix(0.1, -0.3, 2.0)
    assert np.allclose(rotations.matrix_to_rpy(r), [0.1, -0.3, 2.0])
    q = rotations.matrix_to_quat(r)
    assert np.allclose(rotations.quat_to_matrix(q), r)
    q0 = rotations.matrix_to_quat(np.eye(3))
    half = rotations.slerp(q0, q, 0.5)
    assert np.allclose(rotations.quat_to_matrix(half) @ rotations.quat_to_matrix(half), r, atol=1e-9)
