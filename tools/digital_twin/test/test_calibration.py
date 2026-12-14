import numpy as np
import pytest

from iii_twin import calibrate, metrics, rotations, trajectory
from iii_twin.conductors import ConductorSet, beyond_span

# Four straight conductors along x (Gazebo), like the site's cross-section.
LINES = {"c1": (3.1, 9.6), "c2": (4.75, 7.0), "c3": (1.6, 4.8), "c4": (4.75, 2.7)}


def site_conductors(extend=60.0) -> ConductorSet:
    xs = np.linspace(-20, 20, 21)
    return ConductorSet(list(LINES), [np.stack([xs, np.full_like(xs, y), np.full_like(xs, z)], 1)
                                      for y, z in LINES.values()], extend)


def line_points(rng, n=400, noise=0.03, shift=(0.0, 0.0, 0.0)):
    pts = []
    for y, z in LINES.values():
        x = rng.uniform(-15, 15, n)
        pts.append(np.stack([x, y + rng.normal(0, noise, n), z + rng.normal(0, noise, n)], 1))
    return np.concatenate(pts) + np.array(shift)


def test_nearest_distance_components_and_the_extension_past_the_ends():
    c = site_conductors()
    near = c.nearest(np.array([[0.0, 3.1 + 0.2, 9.6 - 0.5], [35.0, 4.75, 7.0 + 0.1]]))
    assert c.ids[near.conductor[0]] == "c1" and near.distance[0] == pytest.approx(np.hypot(0.2, 0.5))
    assert near.vertical[0] == pytest.approx(-0.5) and abs(near.lateral[0]) == pytest.approx(0.2)
    # 15 m past the modelled end: measured across the line, flagged as beyond the span.
    assert near.distance[1] == pytest.approx(0.1) and beyond_span(near, c).tolist() == [False, True]
    clamped = site_conductors(extend=0.0).nearest(np.array([[35.0, 4.75, 7.1]]))
    assert clamped.distance[0] == pytest.approx(np.hypot(15.0, 0.1))


def test_the_session_offset_recovers_a_known_shift_among_parallel_conductors():
    rng = np.random.default_rng(1)
    c = site_conductors()
    # Perceived = truth shifted across (y) by -0.4 m and down by 0.6 m, plus clutter.
    pts = np.vstack([line_points(rng, shift=(0.0, -0.4, -0.6)), rng.uniform([-15, -5, 0], [15, 10, 12], (800, 3))])
    offset = calibrate.session_offset(pts, c, span_across=(-2, 2), span_vertical=(-2, 2))
    direction, normal = calibrate.site_line_frame(c)
    shift = offset.gazebo_xyz
    assert shift[1] == pytest.approx(0.4, abs=0.02) and shift[2] == pytest.approx(0.6, abs=0.02)
    assert offset.cost_ratio_second_best > 1.2


def _hover_trajectory(t_ns, pos, yaw):
    n = len(t_ns)
    quats = np.array([rotations.matrix_to_quat(rotations.rpy_to_matrix(0.0, 0.0, y)) for y in yaw])
    return trajectory.Trajectory(np.asarray(t_ns, np.int64), pos, quats, pos.copy(), np.zeros(n, int), [],
                                 np.zeros((n, 3)), np.zeros(n, bool), 0, 0.0, np.zeros(3))


def test_the_radar_mount_rotation_is_recovered_from_conductor_returns():
    rng = np.random.default_rng(2)
    c = site_conductors()
    true_mount = (np.array([0.0, -0.2, 0.04]), rotations.rpy_to_matrix(np.pi / 2, np.radians(3.0), -np.pi / 2))
    prior = (true_mount[0], rotations.rpy_to_matrix(np.pi / 2, 0.0, np.radians(-86.0)))  # 3 deg pitch and 4 deg yaw off
    flights = []
    for k, (y0, z0) in enumerate([(2.0, 2.0), (4.0, 1.0), (3.0, 3.5)]):
        t = np.arange(0, 60_000_000_000, 100_000_000, dtype=np.int64)
        pos = np.stack([np.linspace(-8, 8, len(t)), np.full(len(t), y0), np.full(len(t), z0)], 1)
        yaw = np.radians(np.linspace(-60, 60, len(t)) + 30 * k)
        traj = _hover_trajectory(t, pos, yaw)
        # Returns: conductor points within 10 m, expressed in the radar frame of the true mount.
        pts_mm, pts_t = [], []
        for i in range(0, len(t), 3):
            world = line_points(rng, n=3, noise=0.02)
            world = world[np.linalg.norm(world - pos[i], axis=1) < 10]
            r_body = rotations.rpy_to_matrix(0.0, 0.0, yaw[i])
            in_drone = (world - pos[i]) @ r_body
            pts_mm.append((in_drone - true_mount[0]) @ true_mount[1])
            pts_t.append(np.full(len(world), t[i]))
        flights.append(calibrate.RadarFlight(f"f{k}", np.concatenate(pts_mm), np.concatenate(pts_t), traj))
    result = calibrate.radar_mount(flights, c, prior, {f.name: (0.0, 0.0) for f in flights})
    angle = np.degrees(np.arccos(np.clip((np.trace(result.rotation.T @ true_mount[1]) - 1) / 2, -1, 1)))
    assert angle < 0.5, result.as_dict()
    assert result.quality["after"]["within_0.15m"] > result.quality["before"]["within_0.15m"]


def test_duplicates_ghosts_and_misses_per_message():
    c = site_conductors()
    t = np.array([1, 1, 1, 2], np.int64) * 1_000_000_000
    lines = np.array([[0, 3.1, 9.6], [0.5, 3.2, 9.6], [0, 0.0, 0.5], [0, 4.75, 7.0]])
    radar_t = np.array([1, 1], np.int64) * 1_000_000_000
    radar = np.array([[0, 1.6, 4.8], [1, 3.1, 9.6]])
    out = metrics.duplicates_and_misses(t, lines, c, radar_t, radar)
    assert out["messages"] == 2 and out["duplicate_messages"] == 1 and out["duplicates"] == {"c1": 1}
    assert out["ghost_lines"] == 1 and out["missed"] == {"c3": 1}


def test_the_final_hover_below_a_conductor():
    c = site_conductors()
    t = np.arange(0, 20_000_000_000, 50_000_000, dtype=np.int64)
    z = np.where(t < 8_000_000_000, np.linspace(0, 3.3, len(t)), 3.3)
    pos = np.stack([np.zeros(len(t)), np.full(len(t), 1.6), z], 1)
    traj = _hover_trajectory(t, pos, np.zeros(len(t)))
    traj.velocity[:] = 0.0
    traj.velocity[t < 8_000_000_000, 2] = 0.5
    hover = metrics.final_hover(traj, c, planned_below_m=1.5)
    assert hover["conductor"] == "c3" and hover["below_m_median"] == pytest.approx(1.5, abs=1e-6)
    assert hover["below_error_m"] == pytest.approx(0.0, abs=1e-6)
