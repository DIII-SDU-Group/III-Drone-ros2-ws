# III-Drone Documentation

Core runtime documentation remains in the package and subsystem guides:

- `runtime-launch-and-node-graph.md` for the supervised ROS graph.
- `simulation-and-px4-integration.md` for SITL, PX4, and HIL topology.
- `px4-hil-ethernet-baseline.md` for the one-time physical-PX4 HIL transport baseline.
- `px4-parameter-baselines.md` for the per-profile PX4 parameter baselines,
  `iii px4 param-baseline`, adopting the flight controller's values into them
  (`--adopt`), and the check before every system boot and start.
- `opti-track-lab-readiness.md` for the OptiTrack lab facts, the motion-capture
  data flow, one-time commissioning (lab Wi-Fi, stack ROS domain, PX4 baseline
  `deployment/px4/parameters/opti_track.params`), and the acceptance boundary of the
  `opti_track` profile.
- `opti-track-lab-session-checklist.md` for the per-session OptiTrack lab flight
  procedure, the mission ladder, and the motion-capture outage response.
- `field-inspection-operations.md` for physical flight operation.
- `charger-gripper-safety.md` for how the charger/gripper never releases a
  perched aircraft by itself: the node's OPEN gate, why restarts on the cable
  are safe, the GUI's operator override, the CLI-only bench override, the
  aircraft bench test and the SIM prompt; section 8 says what lives in the
  public driver repository (`src/magnetic-charger-gripper-ros2`) and what
  stays in III, and summarizes the board's serial protocol.
- `flight-data.md` for the per-flight records (rosbag, III logs, PX4 logs), the
  system daemon's flight data module and `iii flight-data`.
- `logging-conventions.md` for what III logs at which level and rate, the
  logging lint in every III package's tests and the flight log budget.
- `flight-record-diagnosability-audit-2026-12-12.md` for whether one flight's
  record explains any issue of that flight on its own: the weekend's findings
  replayed from their records, the coverage per area on `real` and
  `opti_track`, and what was added.
- `live-visualization.md` for `iii viz`: forwarding a visualization profile's
  topics from the Pi over Wi-Fi to RViz on the laptop, replaying pulled
  flights under a terminal UI, and the site's true power-line structure
  (`deployment/sites/`, shared with the workstation's replay tooling).
- `digital-twin-replay.md` for real field flights replayed in the SIM world
  (RViz twin, Gazebo kinematic replay), the site's georeferencing and
  calibration, and the perception metrics against the true conductors.
- `host-provisioning.md` for the editable Pi workflow.
- `deployment-hardware-roles.md` for the Pi, PX4, Wi-Fi, and OptiTrack links
  and the stack ROS domain.
- `ground-computer-installation.md` for the native operator workstation and
  field ground-computer install, pins, paths, and runtime routing.
- `host-development-commands.md` for everyday workstation commands.
- `testing.md` for the III test suite (FAST and FULL modes, parallelism) and
  the targeted, frontend and SIM test procedures.
- `local-ci.md` for the workstation's pull-based local CI (`iii-local-ci`).
- `field-readiness-todo.md` for the open items to close before field flights.
- `field-test-2026-12-04.md` for the first field day's on-site checks and the
  manual shake-down flight.
- `pi-cpu-load-2026-12-09.md` for the Pi's CPU load: the recorder's cost
  model, the ranked consumers, the measurement plan and the thermal note.
- `local-record-registry.md` for where the CLI, configuration, and ground-control
  companion keep local operation records.
- `adr/0010-developer-field-deployment.md` for the deployment decision.

Deployment is intentionally developer-first: ordinary SSH, rsync, an editable
Pi workspace, a cached workstation-side ARM64 cross-build, and normal systemd
services.  It does not use release signing, a receiver, trust stores,
qualification gates, or immutable release slots.
