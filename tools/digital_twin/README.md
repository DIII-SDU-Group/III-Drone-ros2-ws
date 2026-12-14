# Digital-twin replay (`tools/digital_twin`)

Real field flights replayed in the SIM world: the SIM's power-line site comes
from photogrammetry of the real HCA site and carries WGS84 coordinates, and
the aircraft flies RTK, so a recorded flight can be placed in it and its
perception measured against the true conductors. Method, findings and the
2026-12-08 results: [docs/digital-twin-replay.md](../../docs/digital-twin-replay.md).

## Commands

`./tools/digital_twin/twin` runs in the workspace devcontainer: from the host
it finds the main checkout's devcontainer (also from a git worktree), passes
the X display like `iii viz` and runs itself there, on ROS domain 45
(`III_TWIN_DOMAIN_ID`, localhost only). A flight is an id
(`2026-12-08_14-45-57Z`, looked up under `flight-data/<profile>/<date>/`) or
a flight folder (a container path).

```bash
tools/digital_twin/twin site check                       # the site truth against the SIM world
tools/digital_twin/twin analyze 2026-12-08_14-45-57Z     # one flight: calibration and perception metrics
tools/digital_twin/twin calibrate <flight> ... --write   # the site calibration from several real flights
tools/digital_twin/twin rviz 2026-12-08_14-45-57Z --start 250 --rate 0.5   # Part 1: the RViz twin
tools/digital_twin/twin gazebo 2026-12-08_14-45-57Z      # Part 2: the Gazebo kinematic replay (GUI)
tools/digital_twin/twin gazebo 2026-12-08_14-45-57Z --headless --compare --start 270
tools/digital_twin/twin gazebo x --stop                  # stop a running Gazebo replay
```

- `analyze` writes `log/twin/<profile>/<flight>/`: `report.md`,
  `report.json`, `line_errors.jsonl` (every mapper line message against the
  truth), `trajectory.npz` (the placed trajectory) and `overview.png` /
  `line_errors.png`.
- `rviz` publishes the twin (fixed frame `gz_world`) and opens RViz with
  `rviz/twin.rviz`: the SIM world mesh, the true conductors (yellow) and
  pylons, the stored RTK overview (cyan lines, magenta pylon captures), the
  aircraft model and its trail, the radar returns of the last 0.5 s
  (coloured by their distance to the nearest true conductor), the mapper's
  points and lines (green < 0.25 m, yellow < 0.6 m, red beyond, labelled
  with their error), the line direction and a caption with the time, the
  last timeline event and the live errors. `--rate`, `--start`, `--end`,
  `--loop`; `--radar-mount calibrated` places the radar with the site
  calibration's mount instead of the bag's. Seek:
  `ros2 topic pub --once /twin/seek std_msgs/msg/Float64 '{data: 300.0}'`;
  pause: `/twin/pause` (std_msgs/Bool). Closing RViz ends it.
- `gazebo` starts `gz sim` on a generated copy of the SIM world (in
  `/tmp/iii-twin/gazebo/`; the assets are not modified) with the SIM drone as
  a static model, no PX4, and moves it every step (`set_pose`, 50 Hz) along
  the flight's trajectory; its own gz partition (`iii_twin`), so a running
  SIM is untouched. Starting it again restarts it. `--compare` (with
  `--headless`) records the simulated radar and writes
  `gazebo_compare.json` beside the analysis, plus a few cable-camera frames.
  In the GUI, right-click `twin_drone` in the entity tree and choose Follow
  to keep the camera on the aircraft. The GUI stays open after the replay
  until `--stop`.

## How a flight is placed

1. PX4 `vehicle_local_position` (NED about its EKF origin, per sample, so an
   origin change inside a bag is handled) -> WGS84 with PX4's own azimuthal
   equidistant projection (R = 6371000 m) -> the Gazebo world (ENU about the
   world's `spherical_coordinates`) through ECEF on the WGS84 ellipsoid, as
   gz-sim does. Attitude from `vehicle_attitude` (FRD->NED), as the stack's
   `drone` frame (FLU).
2. Real flights only: minus the site file's `field_alignment` (the RTK pylon
   captures), plus the calibrated residual across the line and the vertical
   offset (`deployment/sites/<site>/calibration.yaml`, written by
   `twin calibrate --write`; `iii viz play` can read it too).
3. Perception: the mapper's lines and points (frame `drone`) through the
   same pose; radar returns through the bag's `/tf_static` `drone -> mmwave`
   (or the calibrated mount).

## Code and tests

- `iii_twin/geo.py` (PX4 projection, WGS84/ECEF/ENU, the sphere-to-ellipsoid
  scale), `collada.py` (terrain heights from the world mesh), `site.py` (the
  SIM site; conductors and pylons from the shared site file through
  Supervision's `visualization/site_truth.py`), `trajectory.py`,
  `perception.py`, `conductors.py` (point-to-conductor geometry),
  `calibrate.py`, `metrics.py`, `analyze.py`, `calibration_file.py`,
  `scene.py`, `rviz_twin.py`, `gz_replay.py`, `cli.py`.
- Tests (host, numpy/scipy/yaml): `python3 -m pytest tools/digital_twin/test`
  (geodesy round trips and the ellipsoid scale, the COLLADA reader and the
  site, the shared site file and its staleness check, conductor distances
  past the span, the session offset and the radar-mount fit recovering known
  errors, duplicates/misses and the final hover).
