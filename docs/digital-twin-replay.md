# Digital-twin replay of field flights

Real flights placed in the SIM world (the HCA power-line site), to measure
perception against the true conductors and the SIM's sensors against the real
ones. The tooling and its commands: [tools/digital_twin](../tools/digital_twin/README.md).

- **Part 1, RViz twin** (`twin rviz <flight>`): the SIM world mesh, the true
  conductors and pylons, the stored RTK overview, the aircraft and its trail,
  and the flight's radar returns, mapper points and lines (coloured by their
  error) and line direction, on the flight's clock in the Gazebo world frame.
- **Part 2, Gazebo kinematic replay** (`twin gazebo <flight>`): the same world
  without PX4 and without flight physics; the SIM drone (static) is moved to
  the recorded pose every step, so its radar and camera see the SIM world
  along the real trajectory. `--compare` measures the simulated radar against
  the real one.
- **Analysis** (`twin analyze`, `twin calibrate`, `twin summary`): the
  calibrations and the per-flight metrics below.

The site's true structure is the shared site file
`deployment/sites/hca/powerline_truth.yaml` (see
[live-visualization.md](live-visualization.md#true-power-line-structure));
the twin's calibration is `deployment/sites/hca/calibration.yaml`, beside it.

## Georeferencing findings

- **Gazebo world.** `worlds/hca_full_pylon_setup.sdf`: `spherical_coordinates`
  WGS84, latitude 55.47009678, longitude 10.32940528, elevation 16.0 m,
  heading 0, so x east, y north, z up. The site model `hcaa_pylon_setup` is
  placed at (10, 19, −0.55). The true conductors are the 4 × 25 samples of
  `world_models/hcaa_pylon_setup/conductors.yaml` (in the world frame, the
  same samples the SIM radar, gripper and conductor collisions use); the
  pylons are the `PylonAligned*` meshes. The terrain is a photogrammetry
  patch (`mesh1`, about 110 × 110 m) over a flat satellite-textured plane
  at world z ≈ 0.
- **Height datum.** The world's 16.0 m elevation is effectively above mean
  sea level, not ellipsoidal: the ground-contact calibration puts PX4's AMSL
  altitude within +0.20 m of the SIM ground (below), while the aircraft's
  GNSS reports MSL − ellipsoid = −43.1 m at the site. Gazebo itself treats the
  elevation as an ellipsoidal height; that only matters for absolute
  ellipsoidal heights, not here.
- **Horizontal.** The SIM world is not at the real site's coordinates: the RTK
  pylon captures put the real site 9.70 m north and 22.92 m west of the SIM
  (the shared site file's `field_alignment`, spread 0.09 m between the two
  pylons); the conductors confirm the across-line part of it (below). The
  world's orientation is right: the RTK overview's line direction (bearing
  284°) matches the SIM conductors (283.5°).
- **PX4's local frame is not metric on the ellipsoid.** PX4 projects on a
  sphere of R = 6371000 m; at 55.5° N true distances are 1.0012 (north) and
  1.0034 (east) times PX4's local ones, 4 cm at 12 m and 17 cm at 50 m from
  the EKF origin. The twin converts every sample exactly (local → WGS84 with
  PX4's projection → Gazebo through ECEF), never with one rigid transform.
- **RTK sessions.** Positions are relative to an RTK base that surveys itself
  in per session, so a whole session can be shifted by the survey-in error
  (the "session offset" below).

## Calibration (2026-12-08, seven real flights)

`twin calibrate` over 2026-12-08_13-25-46Z, 14-12-14Z, 14-34-47Z, 14-36-17Z,
14-45-57Z, 15-09-36Z and 15-23-38Z, written to
`deployment/sites/hca/calibration.yaml` (applies to `real` flights).

| quantity | result | how |
| --- | --- | --- |
| (a) vertical datum, ground contact | **+0.197 ± 0.039 m** (7 flights, 0.13 to 0.24) | world height = PX4 AMSL + offset, from every standing segment: the photogrammetry terrain under the aircraft + the CG's standing height (0.258 m: the radar is 0.295 m above the SIM model's skids and 0.037 m above the real CG) − PX4's altitude |
| (a') vertical, conductors | **+0.649 ± 0.109 m** (7 flights) | the same offset fitted to the radar's conductor returns: the SIM conductors sit **0.45 ± 0.11 m higher** than the real lines as the radar sees them (SIM model heights, sag, or a radar height bias; not separable with these flights) |
| (b) horizontal residual | **−0.31 ± 0.19 m across the line** after the field alignment (per flight −0.53 to −0.12, each ±0.01 to 0.03 m) | robust fit of the radar's conductor returns onto the true conductors (the mapper's lines pick the basin, ±2 m search); along the line it is unobservable from parallel conductors and comes from the pylon alignment alone |
| (c) radar mount, pooled | yaw −84.4°, pitch +2.0°, roll 88.3° (config −90°, 3°, 90°); returns within 0.15 m of a conductor 65 k → 102 k, median 0.152 → 0.105 m | rotation shared by the flights, each flight's session offset refitted with it; lever arm kept as measured ([−0.008, −0.24, 0.037]: a free lever arm is not separable from the session offset) |
| (c) uncertainty | leave-one-flight-out σ: **yaw 5.6°, pitch 2.6°, roll 1.7°** | without the F6 flight (13:25, flown with the older radar configuration) the fit is yaw −90.2°, pitch −0.6°, roll 89.3°: the configured yaw and roll, and no support for the 3° tilt; the 5.6° yaw change comes from the F6 flight |

The radar's azimuth (yaw) is not separable from a bias in the dual-GNSS
heading (`GPS_YAW_OFFSET`): both rotate the returns about the vertical. The
SIM shows the size of the effect: with PX4's estimated pose (yaw 2.3° off the
truth) SIM radar returns land 0.35 m (median) from the conductors, with
Gazebo's true pose 0.03 m.

## Per-flight perception metrics

With the site calibration. "In view": the mapper's own `in_field_of_view`;
out-of-view lines are kept, not observed. Missed: the share of (message,
conductor) pairs where the radar returned from a conductor within ±0.5 s and
no mapper line lay within 0.75 m of it. Ghost lines: lines farther than
0.75 m from every conductor. Duplicate messages: messages with two or more
lines on one conductor.

| flight | missions | line ids | line messages (in view) | error median, all (m) | error in view: median / p90 (m) | duplicate msgs | ghost lines | missed | P2 hover below (m): conductor datum / ground datum / own line | lateral (m) |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-08_13-25-46Z | field-maneuvers | 47 | 147635 (0.752) | 0.425 | 0.396 / 0.631 | 14349 of 25718 | 37803 | 0.016 | - | - |
| 2026-12-08_14-12-14Z | - | 4 | 30716 (1.0) | 0.261 | 0.261 / 0.682 | 0 of 7679 | 82 | 0.0 | - | - |
| 2026-12-08_14-34-47Z | powerline-approach-experimental | 10 | 12690 (1.0) | 3.829 | 3.829 / 7.338 | 270 of 3305 | 10098 | 0.648 | 1.45 / 1.967 / 1.581 | -0.142 |
| 2026-12-08_14-36-17Z | powerline-approach-experimental | 39 | 130808 (0.939) | 0.383 | 0.368 / 2.956 | 18599 of 22990 | 36033 | 0.015 | 1.419 / 1.827 / 1.535 | -0.176 |
| 2026-12-08_14-45-57Z | powerline-approach-experimental, powerline-approach-experimental | 13 | 41150 (0.404) | 0.323 | 0.311 / 0.508 | 5015 of 13081 | 2236 | 0.08 | 1.772 / 2.197 / 1.858 | -0.097 |
| 2026-12-08_15-09-36Z | powerline-approach-experimental | 5 | 548 (1.0) | 1.001 | 1.001 / 1.52 | 21 of 229 | 288 | 0.691 | 1.586 / 2.025 / None | -3.387 |
| 2026-12-08_15-23-38Z | reach-charge-leave-experimental | 4 | 4184 (0.656) | 0.217 | 0.197 / 0.423 | 353 of 1232 | 781 | 0.221 | - | - |

- **P2 final hover** (planned 1.5 m below the conductor): 1.42 to 1.77 m
  below conductor_3 with the conductor-based datum, 1.83 to 2.20 m with the
  ground datum, and 1.54 to 1.86 m below the mapper's own line (what the
  aircraft aimed at). The difference between the first two is the 0.45 m
  conductor-height mismatch above.
- **14-34-47Z:** the mapper published the four stored-overview lines (ids
  194, 227, 232, 236, captured at 14:12) as in view through the flight, 2.4
  to 6 m and 15° away from the true conductors: they behave like lines held
  in the `drone` frame and not moved with the aircraft. The lines it observed
  itself (ids 1, 2, 3, 9, 16, 22) are 0.08 to 0.5 m from the truth.
- **15-09-36Z:** the final hover is 3.4 m to the side of conductor_3, with
  almost no mapper lines.
- Duplicates are frequent (one conductor carried by two or more lines in
  most messages of 14-36-17Z and 13-25-46Z).

## SIM against reality (Gazebo replay)

`twin gazebo <flight> --headless --compare`: the SIM radar along the real
trajectory against the bag's radar.

| flight, window | real: points/scan, near a conductor (< 0.3 m), median | SIM: points/scan, near, median | same conductors seen (1 s windows) | real conductor return → nearest SIM return |
| --- | --- | --- | --- | --- |
| 14-45-57Z, 270–334 s (approach and final hover) | 3.9, 18.7 %, 0.20 m | 1.1, 100 %, 0.03 m | 59 % | median 0.28 m |
| 14-36-17Z, 515–577 s (whole flight) | 5.8, 25.2 %, 0.20 m | 2.2, 100 %, 0.03 m | 39 % | median 0.29 m |

- The SIM radar models the conductors only (no clutter): every SIM return is
  within 0.03 m of a conductor; three quarters of the real returns are not
  near one.
- The real radar returns from conductors with about 0.2 m scatter
  (SIM 0.03 m: `sigma_cross_m` 0.03, `sigma_normal_m` 0.02 are optimistic).
- The SIM radar sees the top conductor far more often (14-36: 1545 against
  433 returns) and never the lowest one (0 against 78).
- The real bags hold no camera images (`camera_info` only), so the camera
  cannot be compared; the replay saves a few SIM cable-camera frames.

## Validation

- **SIM flight against Gazebo's ground truth** (2026-12-09_13-46-40Z: take
  off, fly to the inspection start, hover, land): the twin's trajectory is
  0.028 m (median, horizontal) from Gazebo's own pose of the drone (p95 of the
  3D error 0.11 m: PX4's estimate), yaw 2.3° off (PX4's heading); the
  ground-contact datum at the take-off spot is −0.002 m.
- The SIM radar's returns placed with Gazebo's true pose and the bag's
  `drone -> mmwave` lie 0.029 m (median) from the conductors (99.8 % within
  0.1 m): the transform chain and the mount convention are right.
- Unit tests (`tools/digital_twin/test`): the projections, the ellipsoid
  scale, the site and its shared file, and synthetic recoveries of a session
  offset and of a 3°/4° radar mount error (within 0.5°).

## Limits

- The along-line position of a real flight rests on the pylon captures
  alone (the conductors cannot observe it).
- (a') and (c) are not separable from radar-specific height or heading
  biases with these flights; flights crossing the line at several headings
  and heights would separate them.
- The radar mount fit keeps the lever arm fixed.
- Only conductors are simulated by the SIM radar; ground and pylon returns
  are not, so point counts and clutter are not comparable.
- No camera comparison (no images recorded).
