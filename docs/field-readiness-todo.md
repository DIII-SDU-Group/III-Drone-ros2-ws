# Field Readiness To-Do

The single list of open work between the OptiTrack lab flights and the first
outdoor flights. It replaces the root `todo` file and gathers the open items from
the OptiTrack worksheet, the GUI v2 acceptance and risk documents, the HIL soak
record, and the frozen backlogs listed in
[historical records](historical-records.md). Tick an item when it is done and
verified, add the date and evidence, and delete it at the next clean-up. Last
consolidated 2026-12-03.

The OptiTrack lab work (sections A and B) is closed. Order of work now: **C**
before the first outdoor flight (including the outdoor test plan, its tooling,
the bench tests of the sensors and the charger/gripper, a manual shake-down
flight, and the separate two-radar data acquisition), **D** in the outdoor
acceptance stages. **E** holds non-blocking items. The on-site items for the
first field day are in the [field test 2026-12-04](field-test-2026-12-04.md)
document.

Nothing here authorizes a flight. Flights follow the
[field inspection operations](field-inspection-operations.md) procedure and the
field test document, with an RC safety pilot.

## Where the OptiTrack lab ended (2026-10-09 to 2026-12-03)

- **Round 1 (2026-10-09 to 2026-11-02):**
  - rigid body 10, the Pi on `OptiTrack_5G` with stack domain 42, the PX4
    `opti_track` baseline and the pose relay;
  - the body-alignment calibration (yaw 88.47°, saved only in the Pi's
    opti_track parameter set; the relay now reads it from its own calibration
    file, so import it once with `iii opti-track import-calibration`, see
    [commissioning](opti-track-lab-readiness.md#5-calibrate-or-import-the-earlier-calibration-once))
    and a hand check of the Motive axes;
  - `EKF2_EV_DELAY` 15 ms measured;
  - GUI custom operations: take-off, hover and land work; two fly-to-position
    rejections were correct (below the minimum target altitude, lowered to
    0.25 m on the Pi only).
- **Round 2 (2026-11-30 to 2026-12-03):**
  - The Pi runs the `opti_track` profile and was deployed from the laptop
    several times, last on 2026-12-03. The CLI output rework is on both sides.
  - III Mission: the RC switch's Mission position starts the selected mission.
    It passed SIM and is deployed with the baseline applied (2026-12-01).
  - Flight data: one record per flight (rosbag, III logs, PX4 log), written by
    the system daemon and pulled with `iii flight-data pull --latest`. It
    passed SIM qualification, recorded every lab flight from 2026-12-02 on, and
    survives a battery cut right after landing.
  - The battery reads in PX4 through the DroneCAN power module (2026-12-03,
    `a5d1c09`). The motor outputs were reassigned on 2026-12-01 (`23b7d3d`).
  - Airframe: after the in-flight PX4 reset of 2026-12-02 (loose main battery
    connector, reseated), the motor mounts were readjusted until the aircraft
    flew well again. Hover needs about 0.8 of full thrust; by decision
    (2026-12-03) we fly with this margin and expect it to behave better
    outdoors, away from the walls and the floor. Both baselines hold
    `MPC_THR_HOVER` 0.80.
  - The transmitter's SD card was replaced (EdgeTX 2.6.0, model "III2"; backup
    in `~/tx16s-sd-backup-2026-11-30`), the throttle stick fixed and the
    receiver failsafe set.
- **Closed without flying (2026-12-03):** a GUI position step, missions M1–M4
  (M1 was cut short by the 2026-12-02 reset), the whole-GUI exercise, the
  pilot-takeover and hand-over checks, the motion-capture outage, an endurance
  flight and the outdoor rehearsal. The outdoor ones are carried into the test
  plan (C5) and the open-area stage (D). The worksheet values not captured
  (pose-stamp clock, Wi-Fi round-trip time, distance to the nets) are only
  needed in the lab.

## C. Before the first outdoor flight

### C1. Software qualification (SIM, then HIL)

- [ ] **Soak-verify the item 55 fix.** Item 55 is the reference-stream hand-over
      race, fixed in Core `0e4e18a` (workspace `6d9a682`, 2026-11-27). Run 49,
      the last soak run, started before the fix, so no soak has run on it yet.
- [ ] **Cable landing in wind.** Soak runs 43 and 44 hit the three-abort limit
      at 1.75 m/s wind. The harness is fixed; the landing's robustness in wind is
      not. Decide the wind limit for the field, or improve the landing.
- [x] 2026-12-04: **CableTakeoff on the real profile.** Resolved: CableTakeoff
      always builds one jerk-bounded quintic from the measured state
      (`cable_takeoff_maneuver_server.cpp:363`), on every profile; the
      `cable_takeoff_MPC_*` parameters were retired with the legacy MPC
      (2026-12-09, see the unused parameters below).
- [ ] **Pi USB-Ethernet carrier loss.** The adapter lost carrier for 3 s during
      a soak. Check whether the aircraft's flight-controller link uses the same
      kind of adapter, and how the stack rides through a dropout.
- [ ] **Debug log levels.** `setup/node_log_levels.bash` leaves the trajectory
      generator, maneuver controller, mission executor, BT and PX4 mode at
      `debug`, which was meant to be temporary. Check what the Pi uses, and its
      CPU load.

### C2. Real parameter set review

An active to-do (2026-12-03), not a deferred review: do it before any automated
outdoor test. The HIL soaks qualified the **sim** set. Adopt its system values into the
`real` family, and measure only what is hardware-specific (device paths, sensor
mounts, gripper geometry, RC and battery values).

- [ ] Review the remaining real-vs-sim differences:
  - V-gate apex −0.06 vs −0.16, half-width, and grace 0.0 vs 0.8 s;
  - landing safety margins: xy 0.1 vs 0.4, cone 0.05 vs 0.35;
  - maximum initial distance error 0.25 vs 2.0;
  - `select_target_line_method` (`closest_xy_above` vs `farthest_above`);
  - `cable_aware_clearance_m` 1.0 vs 2.0;
  - controlled-cancel velocity threshold 0.08 vs 0.25;
  - `minimum_target_altitude` 1.0 vs 0.5;
  - the `pl_mapper` matching, minimum-distance and view-cone values.
- [ ] `pl_mapper/min_point_dist` and `strict_min_point_dist`: 0.5/1.0 in real,
      0.09/0.15 in sim (the cable-landing sharpening step 1). Confirm them
      against the real mmWave sensor at close range.
- [ ] Measure on the airframe:
  - the radar transform (`/tf/drone_to_mmwave`);
  - the gripper transform and V-gate geometry;
  - the cable-landing safety margins;
  - the mapper gates.
- [ ] Lower `/mission/manual_stick_input_threshold` (real 0.35, sim 0.1). It
      must stay below PX4's own 30 % stick override.
- [x] 2026-12-04: **The `real` parameter review** (this section): reviewed
      line by line with the user and committed (Configuration `b16a334`);
      values to tune on site are listed in docs/field-test-2026-12-04.md
      ("Parameter tuning in the field").
- [ ] **Calibrate the cable camera.** The real set still points `usb_cam` at
      its example calibration (`camera_name: test_camera`,
      `camera_info_url: package://usb_cam/config/camera_info.yaml`). Nothing
      reads it today (perception uses only the line direction), but bags and
      future features need the real intrinsics: calibrate with a checkerboard
      and point `camera_info_url` at the stored file.
- [x] 2026-12-09: **Legacy MPC parameters retired.** The legacy MATLAB MPC
      was removed from the whole system, with every parameter that belonged to
      it: `cable_takeoff_MPC_*`, `cable_landing_MPC_*`, `position_MPC_*`,
      `MPC_N`, `MPC_use_state_feedback`, `cable_landing_use_mpc`,
      `fly_to_position_use_mpc`, `fly_to_object_use_mpc` and
      `generate_trajectories_asynchronously_with_delay` (it only acted on MPC
      requests). They are gone from the parameter manifest and both tracked
      defaults; a living set that still holds them retires them into a shadow
      record at its next start. Nothing that flies changed: the defaults
      already used interpolation for every maneuver.
- [x] 2026-12-09: **Cable landing is line PID only.** The user decided that
      interpolation does not replace the MPC: `cable_landing_controller_type`
      and the trajectory-generator landing path are gone, with the parameters
      only that path read (`cable_landing_reference_truncate_radius`,
      `cable_landing_target_upwards_velocity`) and trajectory mode 1. A living
      set that still holds them retires them into a shadow record at its next
      start.
- [ ] **Unused parameters to retire** (found in the 2026-12-04 review): in
      both parameter sets `cable_landing_safety_margin_max_xy_position_error`,
      `cable_landing_safety_margin_cone_slope` and
      `cable_landing_safety_margin_cone_tolerance` are read but discarded
      (`cable_landing_maneuver_server.cpp:1632,1684-1685`: replaced by the
      gripper V-gate). Retire them (parameter manifest, both sets) or document
      them as inert. (`cable_landing_target_upwards_velocity` was retired
      2026-12-09 with the cable-landing controller choice.)
- [ ] **`cable_landing_max_retries` is not used** (found 2026-12-03). It is
      `mission/continuous_mission_orchestrator/cable_landing_max_retries: 3`
      in `III-Drone-Configuration/config/_params.yaml` and in
      `config/parameters_icra.yaml`, for the removed
      `ContinuousMissionOrchestrator` node. Neither file is loaded, the
      parameter is not in `config/parameters/parameter_manifest.yaml` nor in the `real`
      or `sim` set, and no code reads it (only the stale Doxygen HTML under
      `III-Drone-Core/docs/html`, removed 2026-12-09, named it). The real limit of three landing
      attempts is `num_attempts="3"` on `RetryUntilSuccessfulOnAborted`
      (`landing_maneuver_retry_until_successful_on_aborted`) in
      `III-Drone-Mission/behavior_trees/reach_cable_tree.xml`; it counts only
      landings Core accepted and then aborted. Decide: (a) wire the tree limit to
      a real parameter (add it to the parameter model and both sets, and have
      the decorator read it through the configuration), or (b) retire the
      parameter (delete it from the two legacy files) and keep the limit in the
      tree, documented there. Nothing was changed for 2026-12-04.
- [x] 2026-12-03: **Payload status rate.** The charger/gripper board sends one
      status frame per second, by design; the node reads every byte it gets.
      `/inspection_demo/battery_topic_timeout_s` is 3.5 s in `real` (was
      2.0 s, which one late frame turned stale).
- [ ] **Gripper status at 1 Hz in SIM.** The stack learns of a cable capture
      or release up to about 1 s late, and gripper commands go out every
      500 ms. SIM qualified the cable landing and take-off with the simulated
      charger/gripper at 50 Hz. Set the simulated node to 1 Hz, as the real
      board, and re-qualify the cable landing and take-off in SIM before any
      cable work. Optionally lower `battery_voltage_avg_filter_size` and
      `charging_power_avg_filter_size` (10 samples = 10 s at 1 Hz).
- [ ] Decide the SIM battery and charger model values against the real pack and
      charger (`simulated-charger-gripper-plan.md`): capacity, efficiency and
      charge power. They drive the recharge thresholds.
- [ ] Confirm the mission specification and behaviour trees the `real` profile
      installs are the production inspection mission, not a test one.
- [ ] Any parameter new in the defaults reaches the Pi only through
      `iii deploy dev --build`, because the installed schema must know it.
      Build-deploy after this review.

### C3. PX4 and airframe

- [ ] **Battery failsafe.** PX4 reads the battery from the DroneCAN power
      module since 2026-12-03 (`UAVCAN_SUB_BAT` 1, `SENS_EN_INA226` 0). Checked
      in the flight logs of 2026-12-03: always connected, 23.5–25.1 V,
      up to 40 A, no warning. With `UAVCAN_SUB_BAT` 1 PX4 takes the module's
      own state of charge, and the warnings compare that against `BAT_*_THR`;
      `BAT1_N_CELLS`, `BAT1_V_EMPTY` and `BAT1_V_CHARGED` are not used. The
      module's value is a straight line of the instantaneous voltage:
      0 % at 3.50 V and 100 % at 4.20 V per cell (fit residual 0.3 %), with no
      load compensation. It drops by about 0.25 under hover load (0.83 at rest
      to 0.58 in flight). So the critical level (7 %, Land) means 3.55 V per
      cell under load and low (15 %) means 3.61 V; and since PX4 never lowers
      a warning, a sag in a climb can latch it. 2026-12-03: both baselines
      set `UAVCAN_SUB_BAT` 2 (PX4 filters the voltage and current through its
      own battery model: 6S, 3.6–4.20 V per cell, internal resistance
      estimated). 2026-12-04: full raised from PX4's default 4.05 to 4.20 V
      per cell, because 24.16 V at rest showed 95 % in QGC, and
      `BAT1_CAPACITY` 7000 mAh so PX4 counts the current. Remaining: apply
      the baseline and reboot the flight controller, check the remaining value
      at rest and in a hover, and check
      the warning on the ground by raising `BAT_LOW_THR` above the current
      remaining value for a moment (props off). Also confirm the stack's
      battery threshold (22.6 V on the Pi) against the same levels. The
      gripper/charger reading no longer needs forwarding to PX4.
- [x] 2026-12-03: **GNSS and IMU offsets, dual-RTK heading, outdoor
      geofence:** moved to the [field test 2026-12-04](field-test-2026-12-04.md)
      document, to do on site.
- [x] 2026-12-03: **RC-loss action:** decided to stay at none
      (`NAV_RCL_ACT 0`, `COM_RC_LOSS_T` 5 s, as in the real baseline). The
      safety pilot flies every flight.
- [x] 2026-12-03: **Hover thrust:** `MPC_THR_HOVER` 0.80 in both baselines,
      from the 2026-12-01 to 12-03 hovers (thrust setpoint 0.79–0.89, mean
      motor output 0.71–0.77). The aircraft gets it with the next
      `iii px4 param-baseline`. Re-measure if the outdoor payload differs.
- [ ] Apply the real baseline (`iii px4 param-baseline --profile real`) and
      provision the Pi for `real`.
- [ ] The flight controller runs the workspace's latest built PX4. Reflash if
      not (carried over from the lab).
- [x] 2026-12-03: **`iii px4 reboot`** ran successfully on the aircraft
      (disarmed, props off). SITL try still in the workstation SIM run.
      Reboots the flight controller
      through the Pi, refused unless it is disarmed and landed and nothing
      runs (III stopped, or `--restart-iii`); see
      [PX4 parameter baselines](px4-parameter-baselines.md). Unit-tested.
      Remaining: try it against SITL on the workstation, then once on the
      aircraft (disarmed, props off) after the next deploy, for the
      `UAVCAN_SUB_BAT` change above and the on-site offsets.

### C4. Field ground computer and deployment

- [ ] **Build-deploy from the laptop.** Run one `iii deploy dev --build` from
      the laptop to the Pi, then an incremental one after a small change, with
      the internet off. The builder image itself was verified on 2026-10-26,
      and build-deploys from the laptop over the lab network worked many times
      from 2026-11-30 to 2026-12-03; only the offline run is missing.
      Not needed for 2026-12-04: the field day has internet (decided
      2026-12-03).
- [ ] **`iii deploy missions`.** After a build-deploy, run
      `iii deploy missions --host <pi> --dry-run`, then a real install of a
      changed mission.
- [ ] **Installed GC to Pi route.** Accept live, on the laptop, the route from
      the installed GC to the Pi: GUI and routed `iii` commands. The 2026-11-02
      lab use counts as partial evidence; repeat it on the field network.
- [ ] **Field network.** Decide which network the Pi and the laptop share
      outdoors (Wi-Fi slot for `real`, or the field router), and how `iii.local`
      or the address is found there. Provision it, and test it before leaving.
      In the lab mDNS sometimes failed to resolve `iii.local` right after the
      Pi booted (2026-11-02, 11-30, 12-01). Since 2026-12-03 the CLI falls
      back on its own to the address `iii.local` last resolved to, with a note
      and the name's host key
      ([ground-computer install guide](ground-computer-installation.md#when-iiilocal-does-not-resolve));
      verify it on the field network.
- [x] **Provisioning across a network switch.** On 2026-12-03
      `iii host provision --profile real --wifi-ssid SDU-GCS`, run over the
      OptiTrack Wi-Fi, switched the Pi's Wi-Fi mid-run, cut its own SSH session
      and hung; the rerun then hung on Ansible's SSH connection left bound to
      the old network. Fixed the same day: a run that changes the Wi-Fi it
      arrived on finishes every task, then the Pi switches about 15 s later
      (the CLI names the network and how to find the Pi), and each run uses its
      own SSH connection sockets
      ([host provisioning](host-provisioning.md#switching-profiles)).
      Evidence: unit tests, and the real role run over SSH against the
      systemd target container (deferred, immediate, pending-retry and check
      mode). The next profile switch over Wi-Fi on the Pi confirms it live.
- [ ] **Clock without internet.** Set up chrony on the laptop as the Pi's time
      source (`iii host clock sync`), and test it with the internet off.
      Not needed for 2026-12-04: the field day has internet.
- [ ] **Commands from the root `todo`:**
  - pull rosbags from the Pi: done, now `iii flight-data pull` (one record
    per flight), with `clear` that warns about flights not pulled yet;
  - pull the source back from the Pi, for fixes made in the field;
  - make the PX4 log transfer fast enough for long flights: done; the Pi
    downloads each flight's PX4 log at about 850 kB/s after the flight.
- [ ] **Integration PR.** Merge `DIII-SDU-Group/III-Drone-ros2-ws#43`
      (`deployment-infrastructure-redesign`) and its submodule PRs, or agree
      which branch the field build comes from.

### C5. Outdoor test plan and tooling

- [ ] **Write the full outdoor test plan, and design the scripts, missions and
      procedures behind it, so that the field days move quickly.** Priority
      after the first field day. The plan lists every test from the
      shake-down flight (C7) up to the power-line site (D). For each test it
      gives:
  - its purpose and preconditions;
  - its steps;
  - its pass and stop criteria;
  - who does what (pilot and operator);
  - what to record.

  It takes in the GUI v2 acceptance stages, the risk-register rows, the open
  items of C1–C3, and the outdoor-only checks (GNSS heading, wind, the
  perception and the cable). Each test is either a single flight or a group of
  flights done on one battery. It also takes the lab checks that were closed
  without flying: a GUI position step, the OptiTrack-style mission ladder
  (hover, manoeuvres, cycle, mode loop), III Mission started airborne from the
  switch, the whole-GUI exercise, pilot takeover (RC/QGC from a stack mode, a
  mission and a custom operation; the stick-override threshold; Global Hold;
  lease expiry), the mission/custom-operation hand-over, resume after a manual
  takeover (decide the behaviour first), and an endurance flight for the
  flight time per pack.
- [ ] **Prepare the scripts, mission specifications and tooling** for running
      each test and recording its result: mission specs and trees per test, and
      a result record per test and flight that names the flight log, the rosbag,
      the parameter set and the deployed revision. 2026-12-03: the
      OptiTrack-style mission ladder exists outdoors as `field-hover`,
      `field-maneuvers`, `field-cycle` and `field-mode-loop` (real, sim, hil;
      experimental): every target is an offset from the origin stored at
      mission start, 3.0 m to 4.0 m above the take-off point and within 2.5 m
      across, at the real set's interpolation limits (Mission README,
      "Field Flight-Basics Missions").
      Remaining: a SIM run of each on the workstation, and the result record.
- [ ] **A missing peripheral no longer blocks missions.** 2026-12-03: payload,
      perception, sensor and overview entities are optional capabilities
      (`system_spec.py`); the mission executor and custom operations depend
      only on control. A missing camera, radar or charger/gripper serial port
      leaves `iii system status` degraded with the entity and reason, and the
      executor refuses only the missions that need it (inspection,
      reach-charge-leave); the field flight-basics missions and custom
      operations stay available ([node graph](runtime-launch-and-node-graph.md)
      2.6, [mission layer](mission-and-behavior-layer.md) 5.2). pl_mapper's
      activation no longer waits forever for the radar transform (10 s).
      2026-12-03: the radar driver's failed configure/activate returns
      FAILURE (Unconfigured/Inactive, ports closed, reason logged) instead of
      ending Finalized, so a later `iii system start` brings the radar up
      without a process restart (fake-radar tests in `iwr6843aop_pub`).
      Remaining: the SIM boot with a perception/payload entity forced to fail
      on the workstation; on the aircraft, start with the radar unplugged
      (degraded), plug it in, `iii system start` (radar and `pl_mapper` come
      up).
- [ ] **Run as much as possible from transmitter switches.** Design the
      triggers: which aux channels start, proceed, pause and end a test step or
      mission. PX4's kill switch and flight-mode switch stay PX4's own, and a
      stack trigger never arms. Then implement the triggers, map them in the
      `real` baseline (and in `opti_track`, for the rehearsal), and test them in
      SIM and HIL first.
- [ ] **Build and verify the flight data tooling, so that every flight is
      recorded and kept.** 2026-12-02: one record per flight (rosbag, III
      logs, PX4 logs; docs/flight-data.md), written by the system daemon and
      pulled with `iii flight-data pull --latest`. Done: SIM qualification
      on the workstation passed with a clean endurance run (`964cd55`), and
      every lab flight since 2026-12-02 was recorded. Flights opened before
      the Pi's clock synchronizes are re-dated (`8389b30`, `020f434`). A
      battery cut right after landing (2026-12-03) lost the PX4 log and a bag's
      metadata; PX4 logs and bags are now fsynced and recovered at the next
      daemon start (`fb3824f`, `ad13365`), and the lost log was recovered from
      the SD card. `flight.yaml` summarizes every bag, and a clock step before
      anything ran no longer leaves a near-empty `rosbag` beside `rosbag_2`
      (`110cda1`, `553f26d`). Remaining:
  - every topic the analysis needs is in the profile's topic list;
  - a power loss mid-flight (not just after landing) leaves a cut-off flight
    with a readable bag;
  - a post-flight check confirms each bag is complete and readable, and lists
    any missing topics or gaps: done, the pull report below.
- [x] **PX4 logs on demand instead of auto stop.** Done 2026-12-03
      (Supervision `bf80439`, Mission `0119a0f`, Contracts `1e161e5`,
      Runtime `6e5db61`, CLI `e3c9c49`, GC `a5df594`; docs/flight-data.md
      "PX4 logs on demand"): III keeps running after a flight; the auto stop,
      its keep-running list and `III_AUTO_STOP_AFTER_FLIGHT` /
      `III_PX4_LOG_DOWNLOAD_WHEN` are gone. At each cut the daemon only lists
      PX4's logs and records the flight's log(s) as `on_px4` (`status`,
      `list`, `info` show on PX4 / pulled / missing). `iii flight-data pull`
      (`--latest`, a flight, `--all`) has the daemon download them onto the
      Pi first, refused unless the aircraft is disarmed and landed. While a
      download runs the mission executor's generic PX4 arming check refuses
      arming ("PX4 log download in progress"); the daemon downloads only once
      that check confirmed (III not running: no download). Each listing reads
      `SDLOG_DIRS_MAX` and the SD card's free space and `status` warns when
      PX4's rotation may delete logs still on PX4; a vanished log is
      `missing`. Unit tests: Supervision 270, Mission 26 ctest targets,
      Runtime 515, CLI 357, GC 175. Remaining:
  - SIM qualification on the workstation (`check_flight_recorder_sim.py`:
    two flights in a row, on-PX4 listing, `pull --latest`, arming refused
    during a download, a pull while armed refused, `pull --all`), then on the
    aircraft;
  - measure the download rate with III running (850 kB/s was measured with
    the link otherwise idle) and check that the uXRCE-DDS link does not drop
    messages meanwhile;
  - check whether QGC shows the arming refusal's text or only a generic
    arming-check failure.
- [x] **Pull report.** Done 2026-12-03 (CLI `e3c9c49`): `iii flight-data
      pull` ends with one line per part of each flight: the rosbag (readable,
      duration, topics against the profile's list, gaps between bags, cut
      off), the III logs (node logs, journal) and each PX4 log (pulled, still
      on PX4, missing), each OK or WARN, and the closing `Result:` is a
      warning when anything is missing or cut off. Remaining: see it on the
      workstation SIM run and the first field pull.
- [x] **Live visualization and rosbag playback.** Show selected topics live
      on the laptop over the Wi-Fi link (for example perception tests before
      a flight), and replay pulled bags with the same views. 2026-12-03:
      done as designed ([live visualization](live-visualization.md)):
  - visualization profiles `flight`, `perception` and `powerline` in
    III-Drone-Supervision `config/visualization/`, each a topic list with
    QoS, rate limits and an RViz configuration (from `field_rviz.rviz`);
    the tests check every topic name against the publishing code and every
    RViz display against its profile;
  - on the Pi, `iii viz start <profile>`, `iii viz stop` and `iii viz status`
    run the system daemon's supervised `viz_bridge` (off by default): a
    `domain_bridge` from the provisioned stack domain (42) into the
    visualization domain (`iii_viz_ros_domain_id`, 43), and a lazy rate
    limiter for point clouds, the compressed camera image and fast poses
    (raw images are refused). `iii system status` shows when it forwards.
    `iii host provision` installs `ros-jazzy-domain-bridge` (a binary
    package; nothing builds on the Pi);
  - on the laptop, `iii viz open <profile>` starts RViz in the devcontainer
    in the visualization domain (unicast discovery to the Pi), and
    `iii viz play <flight> --profile <profile>` replays a pulled flight's
    bag folders one after another into a local-only domain;
  - evidence: in the devcontainer a stand-in stack in one domain and the
    bridge with the perception profile delivered only the profile's topics
    (TF at 50 Hz, the radar limited from 30 to at most 10 Hz, the camera
    from 10 to at most 5 Hz; neither the raw image nor an unlisted topic
    arrived; `test_visualization_bridge.py`), and `iii viz play` of a
    generated two-folder MCAP flight delivered the profile's topics and
    nothing else (CLI `test_viz.py`).
  Remaining, with the user on the Pi:
  - measure the Wi-Fi bandwidth and the Pi's CPU with the `perception`
    profile forwarded and RViz watching (lower the profile's `max_rate_hz`
    if needed), after `iii host provision` and `iii deploy dev`;
  - open RViz once on the field laptop against the Pi (`iii viz open`).
  The Runtime API and GUI do not show the forwarding yet; `iii system status`
  and `iii viz status` do. Stop forwarding before flight.

### C6. Sensors and charger/gripper end to end

2026-12-03, bench in the lab on `real`: all three devices verified through the
stack (radar 20.7 Hz with plausible points, also live in RViz through
`iii viz`; camera 9.1 Hz; charger/gripper status at 1 Hz, battery 23.03 V
against PX4's 23.09 V; perception chain active). Fixed on the way: the radar
board was in flashing mode (SOP switch); usb_cam mis-resolved the
`/dev/iii/cable-camera` link (Supervision `f094580`). Remaining below:
the transforms, detection against a real cable, gripper commands and CLOSED
on a cable, charging.

- [ ] **Sensors, end to end, on the real aircraft.** Test the mmWave radar and
      the cable camera through the perception chain to the conductor estimate
      and the power-line map, against a real cable or a mock-up:
  - the raw data rates;
  - the transforms (see C2);
  - the close-range detection (`min_point_dist`);
  - the estimates the cable landing uses;
  - that the GUI and the rosbags show all of it.
- [ ] **Flash the charger/gripper firmware 2.1 before the next test.** The
      private `magnetic-charger-gripper` repository has protocol 2.1 on branch
      `protocol-v2` (FIRMWARE_VERSION 2.1.0):
  - Protocol: a 15-byte status frame with a checksum, a frame counter and the
    sensed line current. Three RAM-only thresholds that can be set from the
    driver, with defaults at power-on. Open and close are two-byte commands
    (`A5 5A`, `C3 3C`): no stray byte, and no parameter frame that lost
    bytes, can open or close the gripper.
  - Flash it only together with the protocol 2.1 ROS 2 driver: the driver
    refuses a firmware 2.0 or v1 board, and a 2.0 driver refuses this one.
  - Build with `scripts/build.sh`; the user flashes it.
  - Before flight, bench-check: open and close, a parameter set and get, and
    the status frame rate (about 1 Hz).
- [ ] **Charger/gripper, end to end, on the real aircraft.**
  - Open and close the gripper from the stack and the GUI.
  - Check the latch and status feedback, and the serial link at the agreed
    status rate (see C2).
  - Read the battery voltage and current.
  - Charge on a live or bench cable: start, current, end and thresholds.
  - Check the stack's recharge decisions against the readings.
  - Run the failure cases: a serial link loss, and a gripper that does not
    close.
  - Close the gripper with nothing in it and check the status the board
    reports (found 2026-12-03, not verified). Reach Cable commands the gripper
    closed before CableLanding. With `use_gripper_status_condition` true, Core
    marks the vehicle on the cable whenever the status is CLOSED, CableTakeoff
    requires the gripper open, and after an aborted landing the tree accepts
    `VerifyGripperClosed` as a landing. The stack is correct only if the board
    reports CLOSED for a latched conductor, not for jaws closed on air (the SIM
    model reports CLOSED only on a confirmed latch).
  - Since the 2026-12-08 false cable landings (flight review S1) the stack no
    longer trusts one CLOSED frame: a latch is a confirmed run of CLOSED
    frames with the charger's power on a plateau, a cable landing ends with a
    staged thrust reduction the conductor must carry, an aborted landing is
    never taken as a landing, and a latch loss during PX4 Land switches to
    Hold. Before any P3: reduce the conductor current and run the bench test
    in [Charger/Gripper Safety](charger-gripper-safety.md), section 5.1.

### C7. Manual outdoor shake-down flight

Planned for 2026-12-04; see the [field test 2026-12-04](field-test-2026-12-04.md)
document for the on-site steps.

- [ ] Fly the aircraft manually outdoors, safety pilot only, without the stack
      in control. The aim is to see whether the remaining glitches seen in the
      OptiTrack cage come from wall or ground effect there.
  - Fly with the `real` baseline.
  - Check the GNSS heading first (field test document, 2.2).
  - Fly a hover, gentle translations, yaw turns and climbs, at a height clear
    of ground effect, and one hover near the ground for comparison.
- [ ] Read the flight logs against the lab flights:
  - the motor-pair balance and saturation;
  - the yaw torque;
  - vibration;
  - hover thrust;
  - tracking errors.
- [ ] Fix any remaining mechanical issue (motors, mounts, propellers, ESCs,
      vibration damping), then fly again until the logs are clean. The
      automated outdoor tests start only after this.

### C8. SLAM sensor data acquisition (`slam_acquisition` profile)

A separate data-acquisition campaign for the offline development of the next
perception system (a proper SLAM). It is not part of the mission tests in C5 and
D. Decided 2026-12-10:
- a separate runtime profile, `slam_acquisition`, chosen with
  `iii host provision --profile slam_acquisition` on the bench while the
  sensors are fitted, with its own launch and node setup, parameter set, PX4
  parameter baseline, recording list and flight-data folder;
- one combined payload: the cable camera on a tilted mount, the existing
  mmWave radar plus a second one tilted forwards, and the Livox MID-360 lidar
  as the ground-truth sensor. All of them record in the same flights, so the
  lidar sees the conductors in the same body frame and at the same time as the
  radars and the camera;
- a mix of manual flights (Position mode, RC pilot) and automated passes;
- the RTK base keeps surveying itself in per session. Store the overviews
  again in every session (see field inspection operations, operator procedure).

- [ ] **Profile and node setup.**
  - Same as `real` for the Pi network, the PX4 link, RTK, ground control and
    the safety chain.
  - Drivers: the camera, two mmWave radars (two instances, separate
    namespaces, frames and stable device names by USB serial) and the MID-360
    (`livox_ros_driver2` and Livox-SDK2 as new third-party submodules).
  - The perception and inspection stack is off, which frees the Pi 5's CPU.
    The automated passes (below) still run.
- [ ] **Transforms.** The tilted camera, both radars and the lidar, first from
      the mount drawings and a measurement on the airframe, later refined from
      the data (lidar-to-radar and lidar-to-camera calibration). They are
      stored in the profile's parameter set, so every flight record carries
      them.
- [ ] **Recording.**
  - The profile's own topic list: the camera's own MJPEG (no encoding on the
    Pi), both radars raw, the lidar point cloud and its IMU, `/tf_static`, GNSS
    and the PX4 state at full rate.
  - The lidar goes to its own uncompressed recording; zstd on its
    ~5 MB/s (~18 GB/h) would cost about a core.
  - A check after each flight that every stream is complete.
- [ ] **Time sync.** The Pi is the lidar's PTP clock source (linuxptp). The
      camera and radars are stamped on the Pi, and PX4 is synced through
      uXRCE-DDS.
- [ ] **Hardware.**
  - The MID-360 on a USB 3 gigabit Ethernet adapter, keeping the built-in
    port for deployment.
  - Lidar power from the flight battery (9-27 V input).
  - Storage: an SSD on the Pi 5 (open: is one fitted?).
- [ ] **Automated passes.** A simple acquisition mission: passes along the
      stored powerline overview at set lateral offsets, heights and speeds,
      plus hovers near the pylons. It uses only the overview and PX4, not
      perception.
- [ ] **PX4.** A `slam_acquisition` parameter baseline, derived from `real`.
      Re-tune the hover thrust on the bench and in the first hover with the
      heavier payload (MID-360 265 g, mounts, second radar) before any
      outdoor flight.
- [ ] **Rehearsal.** Bench (all streams and time sync), then the OptiTrack lab
      where the cage allows, then the outdoor session.
- [ ] **Flights in the field.**
  - Lidar mapping passes: slow, several offsets and heights along the span,
    hovers near the pylons.
  - Sensor passes: inspection-like approaches, passes under the line, and
    different speeds and distances.
  - All of it with the combined payload, in one base session.

## D. Outdoor acceptance stages

Run these as the outdoor test plan (C5) describes them.

Follow the GUI v2 real-profile acceptance record
(`src/III-Drone-GC/docs/gui-v2-real-profile-acceptance.md`); it is an unsigned
template. Sign the stages in order and do not skip one:

- [ ] Bench (entry gates):
  - MAVSDK and uXRCE agree on the vehicle state;
  - the recording storage is in place;
  - the stop criteria are written down.
- [ ] Propeller-off: the full GUI/runtime command surface.
- [ ] Restrained or tethered.
- [ ] Open area, no cable:
  - pilot hover;
  - GUI take-off, position steps, Hold and land;
  - RC/QGC takeover;
  - Global Hold;
  - lease expiry.
- [ ] Power-line site:
  - overview and pylon capture;
  - activation geometry and rejections;
  - cable landing and take-off;
  - inspection, recharge and resume (Recharge now, Stay/Leave cable, a second
    recharge).
- [ ] Close the "manual acceptance" rows of
      `src/III-Drone-GC/docs/gui-v2-risk-register.md`:
  - Runtime API under systemd;
  - mDNS fallback;
  - MAVLink over the flight controller's Ethernet;
  - PX4/ROS fail-closed on disagreement;
  - configuration write gating;
  - rosbags through the API;
  - the full inspection/recharge cycle;
  - logs through the proxy.
- [ ] Fix the acceptance record's request for "operator-network/firewall
      evidence": the design deliberately has no firewall. Replace it with what
      the network actually offers.

## E. Known limits and non-blocking items

- **Terminal-phase bias.** Terminal tracking cannot correct an absolute
  position bias (`maneuver-action-lifecycle-contract.md`). Outdoors, GNSS/EKF
  bias in the terminal landing phase is corrected only by perception.
- **GUI v2 gaps** (`gui-v2-parity.md`):
  - no live camera/video stream;
  - no charger command (state only);
  - no legacy fly-under/along/double-cable operations.
- **Unauthenticated access.** The runtime API and GUI have no authentication,
  by design. The OptiTrack network is shared with other groups.
- **Sim radar.** It does not model line-of-sight occlusion (`mmwave-conductor-sensor-plan.md`).
- **GitHub issues:**
  - `DIII-SDU-Group/III-Drone-ros2-ws#45`: the launch smoke test fails on
    `powerline-slam`, whose Simulation adds static TFs (4, 5 with Radar-F);
    the fix there is `396ab08`. It stays open until that Simulation change and
    the test fix reach `deployment-infrastructure-redesign` together. That
    merge conflicts with the 2026-12-09 rewrite of
    `tests/integration/test_launch_stack_smoke.py` (supervised system graph):
    keep the rewrite and carry over the per-layout TF checks.
  - `#15`–`#27` (`needs-triage`, May 2026): mostly delivered by later work.
    Triage and close them.
- **MCP tooling:**
  - no generic `service.call` tool;
  - the `logs`/`inspect` pane-capture naming;
  - the snapshot preset framing.

  (`mcp-observation-semantic-improvements-backlog.md`; its other "incomplete"
  items are implemented.)
- **PX4 "No response from N, flagging unresponsive" on mission re-selection.**
  Seen in SIM on 2026-12-01: `MissionExecutor::Stop()` takes the mode node
  off the executor before the modes unregister, so PX4's arming-check
  requests go briefly unanswered. Harmless (arming works afterwards); likely
  older than III Mission. Unregister before removing the node.
- **Flight-data leftovers on the Pi:** four husk folders under
  `opti_track/2026-10-12/` (a journal copy and a stub each; candidates for
  `iii flight-data clear`, with confirmation), and PX4 logs staged before
  Supervision `1a3b133` still carry last-write names.
- **Stale sources on the Pi.** `iii deploy dev` does not delete files removed
  from the workspace unless `--mirror` is given.
- **`mavsdk_server` port 50051** is reachable from the Pi's networks.
- **GUI Map axes.** Without a power line, the Map draws the top-down x/y
  position under the labels "Lateral/Vertical offset". It should switch to a
  top-down view labelled x and y
  (`src/III-Drone-GC/frontend/src/components/MapView.tsx`).
- **Paper figures.** Switch the wind figure from run 45 to run 47
  (`scripts/paper/sim_soak/runs.yaml`).
