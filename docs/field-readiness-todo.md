# Field Readiness To-Do

The single list of open work between the OptiTrack lab flights and the first
outdoor flights. It replaces the root `todo` file and gathers the open items from
the OptiTrack worksheet, the GUI v2 acceptance and risk documents, the HIL soak
record, and the frozen backlogs listed in
[historical records](historical-records.md). Tick an item when it is done and
verified, add the date and evidence, and delete it at the next clean-up. Last
consolidated 2026-12-03.

Order of work: **A** before lab round 2, **B** in lab round 2, **C** before the
first outdoor flight (including the outdoor test plan, its tooling, the bench
tests of the sensors and the charger/gripper, a manual shake-down flight, and
the separate two-radar data acquisition),
**D** in the outdoor acceptance stages. **E** holds non-blocking items.

Nothing here authorizes a flight. Flights follow the
[OptiTrack session checklist](opti-track-lab-session-checklist.md) and the
[field inspection operations](field-inspection-operations.md) procedure, with an
RC safety pilot.

## Where lab round 1 ended (2026-10-09 to 2026-11-02)

- **Done:**
  - Rigid body 10 is in place.
  - The Pi is on `OptiTrack_5G` (hidden SSID) with stack domain 42.
  - The PX4 `opti_track` baseline is applied.
  - The pose relay is ready.
  - The body-alignment calibration was implemented and run (yaw 88.47°). It is
    saved only in the Pi's opti_track parameter set.
  - The Motive axes were checked by hand against PX4 local position: +x, +y and a
    90° turn.
- **Sideways flight and yaw instability:** one diagonal motor pair saturated at
  100 %. After an ESC recalibration and motor-mount adjustment on 2026-11-02,
  the pairs are balanced (0.83/0.75) and Hold is steady.
- **Measured on 2026-11-02:** `MPC_THR_HOVER` 0.70 and `EKF2_EV_DELAY` 15 ms.
  Both are in both baselines.
- **GUI custom operations:** take-off, hover and land work. Fly to position was
  rejected twice. Both were correct rejections: a −1 m step would have ended
  below the minimum target altitude. The minimum was lowered to 0.25 m on the
  Pi only.
- **Built and tested on 2026-11-02 but not yet deployed:**
  - the manoeuvre rejection reason shown in the GUI;
  - live output for `iii system attach`/`logs`.
- **Not yet flown:** a successful GUI position step, and missions M1–M4.

## Where lab round 2 stands (2026-11-30 to 2026-12-03)

- **Done:**
  - The Pi runs the `opti_track` profile (provisioned 2026-11-30 and again
    2026-12-02). It was deployed from the laptop several times, last on
    2026-12-03 with the flight-data power-loss fixes. The opti_track baseline
    matched the flight controller on 2026-12-01.
  - The CLI output rework is on both the Pi and the laptop (2026-12-01).
  - III Mission: the RC switch's Mission position starts the selected mission.
    It passed SIM and is deployed with the baseline applied (2026-12-01).
  - Flight data: one record per flight (rosbag, III logs, PX4 log), written by
    the system daemon and pulled with `iii flight-data pull --latest`. It
    passed SIM qualification and is used after every lab flight. PX4 logs
    download through the Pi at about 850 kB/s, and PX4's clock is kept on UTC.
  - The battery now reads in PX4: the power module is DroneCAN, not INA226.
    Set on the aircraft and in both baselines on 2026-12-03 (`a5d1c09`).
  - Motor outputs were reassigned on the flight controller on 2026-12-01
    (MAIN1–4 → M4, M2, M1, M3); both baselines match (`23b7d3d`).
  - The transmitter's failing SD card was replaced (EdgeTX 2.6.0, model
    "III2"); the old card is backed up in `~/tx16s-sd-backup-2026-11-30`.
- **The airframe is not fit for more than short, gentle lab hovers** (see A5):
  - Hover thrust is 0.79–0.88 (thrust-to-weight about 1.2), against 0.70 on
    2026-11-02. Motors reach 100 % in a plain hover.
  - On 2026-12-02, during the first M1 attempt, PX4 reset in the air and the
    aircraft fell. The cause was a loose main battery connector, now reseated.
  - Since that fall: the counter-clockwise pair (M1, M2) works harder (yaw
    term +0.05 to +0.09 on 2026-12-03, against +0.02 after balancing on
    2026-12-01), a roll wobble of about 1.3 Hz, and about twice the Y-axis and
    roll vibration. The 2026-12-03 14:11Z flight sank about 0.75 m with thrust
    saturated. Slipping motor clamps are suspected.
- **Not yet flown:** M1–M4 to completion, a GUI position step, and the GUI
  exercise.

## A. Before lab round 2

### A1. Commit the uncommitted lab work

- [x] 2026-11-30: committed and pushed on `deployment-infrastructure-redesign`
      (workspace `f5e4f07`, lock updated and verified), with the submodule
      commits:
  - Interfaces `a952130`
  - Contracts `6b82f14`
  - Configuration `c8a6e9f`
  - Core `bce73a4`
  - Mission `2c7dce6`
  - Runtime `9dc1f0d`
  - GC `762091e`
  - CLI `97bbe1b`

  Evidence:
  - the devcontainer build passed;
  - `colcon test` passed for Interfaces, Configuration, Core, Mission, Runtime,
    GC and Supervision (1567 tests, 0 failures);
  - the CLI (310), Contracts (46) and PX4 baseline (16) tests passed;
  - the GUI frontend passed: vitest 165, lint, typecheck and the contracts
    check.

  The `PX4-Autopilot` paper airframe stays uncommitted.

### A2. Deploy to the aircraft and the laptop (landed, disarmed)

- [x] 2026-11-30: ARM64 cross-build of `f5e4f07` on the laptop. Of the 16
      packages, these were rebuilt: Interfaces, Core, Mission and the Micro
      XRCE-DDS agent. The install tree is in `.cache/iii/arm64-cross/install`,
      so the deploy below only rebuilds what changes after it.
- [x] 2026-11-30 to 2026-12-03: `iii deploy dev --host iii.local --build`
      run from the laptop several times, last on 2026-12-03 (flight-data
      power-loss fixes). The Pi was moved from `hil` to `opti_track` with
      `iii host provision` (2026-11-30, again 2026-12-02).
- [x] 2026-11-30: `python3 scripts/install_gc.py --profile deploy` installed
      revision `f5e4f07`, and the cross-builder image is current.
      `iii gc start` serves the new GUI, and its proxy carries the mDNS
      discovery fix. Run `iii gc start` at the lab.
- [ ] Confirm that the Pi-only opti_track values survived the deploy:
      `minimum_target_altitude` 0.25 and `body_alignment_*`. Decide whether
      `opti_track` needs its own tracked minimum altitude: it shares the `real`
      family, where the value is 1.0.
- [x] 2026-12-01: `iii px4 param-baseline --profile opti_track --host
      iii.local --dry-run` reported that the flight controller already matches
      the baseline; the baseline with `COM_FLTMODE6` 3 was applied the same day.
      The battery parameters changed on the aircraft on 2026-12-03 and the
      baselines followed (`a5d1c09`): run the dry run once more before the next
      flight. `MPC_THR_HOVER` 0.70 no longer matches the aircraft (A5).
- [ ] The flight controller runs the workspace's latest built PX4. Reflash if
      not.

### A3. Small fixes worth having in the lab

- [ ] **GUI Map axes.** Without a power line, the Map draws the top-down x/y
      position under the labels "Lateral/Vertical offset". It should switch to
      a top-down view labelled x and y (`src/III-Drone-GC/frontend/src/components/MapView.tsx`).
- [x] **Actionable CLI errors.** Fixed on 2026-11-30 (CLI `cf7e698`). A routed
      command that failed showed only `III_RUNTIME_ROUTE_FAILED: … status 30`
      (seen on 2026-10-09, 2026-10-29 and 2026-11-02, each time because the
      system was not booted). The cause was that the Pi's output was
      discarded on the ground computer; it is now shown. A failure without
      output names the Pi's stderr and suggests `iii system status` on that
      target, and every command ends with one `Result:` line. Lifecycle
      commands report progress while they run.
- [x] 2026-12-01: **Roll out the CLI output changes.** The Pi was deployed and
      the laptop installed at `6063d81`; routed commands work. Live progress
      for `iii host provision` and `iii host image write` followed on
      2026-12-02 (`fc6f4b7`). Original step: update the Pi with
      `iii deploy dev --host iii.local --path tools/III-Drone-CLI`, then
      reinstall the laptop with `python3 scripts/install_gc.py --profile
      deploy`. Do both together: routed commands require the same CLI on both
      sides. The deploy restarts the Pi's system daemon, so do it landed and
      disarmed, then boot and start again.
- [ ] **`iii.local` resolution.** On 2026-11-02 mDNS did not resolve `iii.local`
      on the lab network until retried; nmap found the Pi at `192.168.10.71`.
      It failed again on 2026-11-30 and 2026-12-01 right after the Pi booted,
      and resolved on a retry.
      Document the fallback (the IP address, or `iii host inspect`), or make the
      CLI fall back on its own.

### A4. Worksheet values still to capture

These come from the [readiness worksheet](opti-track-lab-readiness.md#still-to-capture-at-the-lab).
Record them in the worksheet as they are measured.

- [x] The Motive up axis and the world axes (Z-up; +x/+y checked by hand,
      2026-10-09 and 2026-10-29). Recorded in the worksheet on 2026-12-03.
- [x] The rigid-body axes relative to the airframe (nose about 90° CCW from
      rigid-body x, 2026-10-29).
- [x] The body-alignment result: residual 1.4°, uncertainty 0.26°, delay about
      10 ms (2026-10-29).
- [ ] Which clock stamps the pose headers.
- [ ] The Wi-Fi round-trip time. The pose rate is known: 120 Hz into the relay,
      50 Hz out (2026-10-09).
- [ ] The distance from the take-off point to the nearest net. The cage is
      3.4 × 3.9 × 2.6 m.
- [ ] Which payload configuration the hover thrust belongs to. 2026-12-01 to
      12-03 all flew the same configuration (0.79–0.88).

### A5. Airframe fit to fly (blocking)

Found in round 2; see "Where lab round 2 stands". None of B or C7 should go
beyond short, gentle hovers until these are done.

- [ ] **Thrust margin.** Hover is 0.79–0.88 of full thrust; the target is about
      0.5–0.6 (thrust-to-weight 1.8–2). Weigh the aircraft, check propellers,
      motors and battery against the motors' rated thrust, then reduce weight
      or fit more thrust. A lighter, full battery gave 0.80 (2026-12-01).
- [ ] **Hover thrust parameter.** Until the margin is fixed, set
      `MPC_THR_HOVER` to the measured value (about 0.8) in QGroundControl and
      in both baselines. It is still 0.70.
- [ ] **Motor mounts.** Check every motor clamp and arm for play, paint a line
      across each clamp and arm, and check each motor's tilt with an
      inclinometer. Then correct the yaw imbalance (CCW pair high; lean the
      motor tops clockwise seen from above) and re-check the roll wobble and
      the Y vibration in the next log. Also compare the roll and pitch rate
      gains: roll D is about 7× pitch D.
- [ ] **Battery connector.** Powered wiggle test of the main connector after
      the 2026-12-02 in-flight reset; consider a redundant supply through
      POWER2.
- [ ] **Battery reading.** Confirm the voltage appears in a flight log since
      `a5d1c09`, and that a low value triggers PX4's failsafe (see C3).
- [ ] **Transmitter.** Tighten the throttle stick's friction (it slid down when
      tilted), recalibrate the sticks and QGroundControl's RC calibration,
      set the receiver failsafe (it is "not set"), and check PX4's RC-loss
      reaction with the props off.

## B. Lab round 2: what to fly and test

Continue the ladder where it stopped; the earlier rungs passed in round 1.
Re-run the disarmed acceptance (checklist §4) once, after the deploy.

- [ ] GUI custom operations from a GUI take-off at 1.2 m:
  - Hover;
  - Fly to position, `drone`, x = +1, then x = −1;
  - a `world` target;
  - a yaw step.
- [ ] Deliberately send a target that is too low, and check that the GUI shows
      the rejection reason.
- [ ] M1 `opti-track-hover`. Attempted 2026-12-02: aborted about 23 s in by
      the in-flight PX4 reset (loose battery connector).
- [ ] M2 `opti-track-maneuvers`.
- [ ] M3 `opti-track-cycle`, including the case where no Proceed arrives (it
      lands after 60 s).
- [ ] M4 `opti-track-mode-loop`: several laps; end it once from the GUI and once
      by the pilot's stick or mode switch.
- [ ] Hover thrust **with and without the payload**: read
      `hover_thrust_estimate` and record both. The outdoor configuration
      carries the payload. 2026-12-01 to 12-03: 0.79–0.88, one configuration
      only (A5).

- [ ] **RC switch Mission position (III Mission).** 2026-12-01: passed in SIM
      on the workstation (`check_mission_switch_sim.py`: III Mission first,
      the owned mode with the executor in charge 1.00–1.02 s later; Hold ends
      it; nothing starts while disarmed; re-selection registers exactly one
      replacer), deployed, and the opti_track baseline applied (PX4 shows
      "III Mission … Replaces mode: Mission"). Remaining, in the lab: the
      props-off switch check from the session checklist, then
      `opti-track-hover` started airborne from the switch. On 2026-12-02 a
      mission started in the air (`mission_started opti-track-hover`), but it
      was not confirmed to come from the switch, and the flight ended in the
      PX4 reset (A5).
- [ ] **Exercise the whole GUI.** Work through every page and control the
      `opti_track` profile offers, disarmed first and then in flight, and fix
      what comes up:
  - Dashboard;
  - Runtime (boot, start, stop, restart, service actions);
  - Flight (arm, take-off, Hold, land, calibration);
  - Mission (select, start, Proceed, stop);
  - Custom operations (every operation and both frames);
  - Map;
  - Configuration (read, edit, write gating while armed);
  - Rosbags (recorder status and the recordings by date and segment);
  - Logs;
  - Payload and Perception (their empty and unavailable states without the
    payload).

  Record each defect with its page, the steps, and the expected and observed
  results. Fix it, and check the fix in SIM before the next lab session.
  Re-check the fixed controls in the lab. The power-line pages that need the
  cable wait for D.

Things the outdoor flights depend on that the lab can prove more cheaply:

- [ ] **Pilot takeover:**
  - RC/QGC takeover from a stack mode, from a mission and from a custom
    operation;
  - the stick-override threshold (see C2);
  - Global Hold from the GUI;
  - closing the browser or letting the lease expire during a custom operation
    (GUI v2 acceptance, "RC/QGC takeover").
- [ ] **Hand-over between a mission and a custom operation in flight.** It was
      only partly tested in simulation (`custom-operation-remaining-backlog.md`).
- [ ] **Resume after a manual takeover.** From the root `todo`: decide the
      behaviour and implement it, then test it here first.
- [ ] **Motion-capture outage response.** Occlude the rigid body briefly at
      hover with the pilot ready: the relay stops, PX4 falls back, the pilot
      lands. Never touch the lab gateway.
- [x] 2026-12-02: **Post-flight data path.** `iii flight-data pull --latest`
      has pulled every lab flight since 2026-12-02 (first: 75 MB, 29-topic
      bag, PX4 log staged 83 s after landing). Still to check:
      `iii system attach` shows live logs.
- [ ] **Endurance.** One flight to a battery threshold: it gives the flight time
      per pack and checks the stack's battery-voltage threshold from the
      gripper/charger voltage.
- [ ] **Rehearse the outdoor tests (C5) here.** Run every outdoor test that
      needs no GNSS, cable or perception, using the outdoor tooling as it will
      be used in the field:
  - the transmitter-switch triggers;
  - the result recording;
  - the rosbag verification after every flight.

  Fix what the lab finds before going outdoors. Record which outdoor tests
  could not be rehearsed, and why.

## C. Before the first outdoor flight

### C1. Software qualification (SIM, then HIL)

- [ ] **Soak-verify the item 55 fix.** Item 55 is the reference-stream hand-over
      race, fixed in Core `0e4e18a` (workspace `6d9a682`, 2026-11-27). Run 49,
      the last soak run, started before the fix, so no soak has run on it yet.
- [ ] **Cable landing in wind.** Soak runs 43 and 44 hit the three-abort limit
      at 1.75 m/s wind. The harness is fixed; the landing's robustness in wind is
      not. Decide the wind limit for the field, or improve the landing.
- [ ] **CableTakeoff on the real profile.** It still runs the legacy MPC, which
      is not qualified against the jerk-bounded contract that SIM and HIL use
      (Core README). Move `real` to the qualified quintic, or qualify the MPC.
- [ ] **Pi USB-Ethernet carrier loss.** The adapter lost carrier for 3 s during
      a soak. Check whether the aircraft's flight-controller link uses the same
      kind of adapter, and how the stack rides through a dropout.
- [ ] **Debug log levels.** `setup/node_log_levels.bash` leaves the trajectory
      generator, maneuver controller, mission executor, BT and PX4 mode at
      `debug`, which was meant to be temporary. Check what the Pi uses, and its
      CPU load.

### C2. Real parameter set review

The HIL soaks qualified the **sim** set. Adopt its system values into the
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
- [ ] **Payload status rate.** The real `charger_gripper_node` runs a 100 Hz
      timer that reads one serial byte per tick, about 11 frames/s in practice.
      Target 10–20 Hz in both the real and the sim node, and drain every
      available byte per tick.
- [ ] Decide the SIM battery and charger model values against the real pack and
      charger (`simulated-charger-gripper-plan.md`): capacity, efficiency and
      charge power. They drive the recharge thresholds.
- [ ] Confirm the mission specification and behaviour trees the `real` profile
      installs are the production inspection mission, not a test one.
- [ ] Any parameter new in the defaults reaches the Pi only through
      `iii deploy dev --build`, because the installed schema must know it.
      Build-deploy after this review.

### C3. PX4 and airframe

- [ ] **Battery voltage to PX4.** 2026-12-03: PX4 now reads the battery from
      the DroneCAN power module (`UAVCAN_SUB_BAT` 1, `SENS_EN_INA226` 0; it
      read 0 V since 2026-10-08 because only the INA226 driver was enabled).
      Remaining: see the voltage in a flight log, verify that a low value
      triggers the failsafe, and decide whether the gripper/charger reading
      still needs forwarding outdoors. Original note: PX4 reads 0 V, because the
      flight battery is measured by the cable gripper/charger. That makes `COM_LOW_BAT_ACT` and
      the `BAT_*_THR` levels inert, indoors as well. Forward the voltage, and the
      current if available, from ROS to PX4: either MAVLink `BATTERY_STATUS`
      from the Pi, or a `/fmu/in/battery_status` DDS topic, which needs a change
      to PX4's `dds_topics.yaml` (third-party: ask first). Verify that a low
      value triggers the failsafe.
- [ ] Measure the GNSS antenna and flight-controller offsets: `EKF2_GPS_POS_X/Y/Z`
      (the midpoint of the two antennas) and `EKF2_IMU_POS_X/Y/Z`, from the
      centre of gravity, X forward, Y right, Z down.
- [ ] **Dual-RTK heading on the ground.** The real baseline turns the
      magnetometer off (`EKF2_MAG_TYPE 5`) and fuses GNSS heading
      (`EKF2_GPS_CTRL 15`, moving base). Check outdoors, disarmed, that the
      heading is valid and correct before any flight. A wrong or absent heading
      has no magnetometer fallback.
- [ ] **RC-loss action.** The real baseline has `NAV_RCL_ACT 0` (no action)
      with `COM_RC_LOSS_T` 5 s. Decide the outdoor action.
- [ ] **Outdoor geofence.** The lab deliberately has none. Decide for outdoors
      (it is not in any baseline).
- [ ] Hover thrust with the outdoor payload: if it differs from 0.70, set it in
      QGroundControl and in both baselines. It does: 0.79–0.88 measured in the
      lab (A5).
- [ ] Confirm the 6S battery levels in the real baseline and the stack's
      voltage threshold.
- [ ] Apply the real baseline (`iii px4 param-baseline --profile real`) after
      the last lab session, and provision the Pi for `real`.

### C4. Field ground computer and deployment

- [ ] **Build-deploy from the laptop.** Run one `iii deploy dev --build` from
      the laptop to the Pi, then an incremental one after a small change, with
      the internet off. The builder image itself was verified on 2026-10-26,
      and build-deploys from the laptop over the lab network worked many times
      from 2026-11-30 to 2026-12-03; only the offline run is missing.
- [ ] **`iii deploy missions`.** After a build-deploy, run
      `iii deploy missions --host <pi> --dry-run`, then a real install of a
      changed mission.
- [ ] **Installed GC to Pi route.** Accept live, on the laptop, the route from
      the installed GC to the Pi: GUI and routed `iii` commands. The 2026-11-02
      lab use counts as partial evidence; repeat it on the field network.
- [ ] **Field network.** Decide which network the Pi and the laptop share
      outdoors (Wi-Fi slot for `real`, or the field router), and how `iii.local`
      or the address is found there. Provision it, and test it before leaving.
- [ ] **Clock without internet.** Set up chrony on the laptop as the Pi's time
      source (`iii host clock sync`), and test it with the internet off.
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

- [ ] **Write the outdoor test plan.** It lists every test from the shake-down
      flight (C7) up to the power-line site (D). For each test it gives:
  - its purpose and preconditions;
  - its steps;
  - its pass and stop criteria;
  - who does what (pilot and operator);
  - what to record.

  It takes in the GUI v2 acceptance stages, the risk-register rows, the open
  items of C1–C3, and the outdoor-only checks (GNSS heading, wind, the
  perception and the cable). Each test is either a single flight or a group of
  flights done on one battery.
- [ ] **Prepare the scripts, mission specifications and tooling** for running
      each test and recording its result: mission specs and trees per test, and
      a result record per test and flight that names the flight log, the rosbag,
      the parameter set and the deployed revision.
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
      the SD card. Remaining:
  - being fixed on 2026-12-03: `flight.yaml` lists only the first bag when a
    re-date splits the recording into `rosbag` and `rosbag_2`; a near-empty
    pre-sync bag on every cold boot; a cut-off bag that could not be
    reindexed;
  - every topic the analysis needs is in the profile's topic list;
  - a power loss mid-flight (not just after landing) leaves a cut-off flight
    with a readable bag;
  - a post-flight check confirms each bag is complete and readable, and lists
    any missing topics or gaps.

### C6. Sensors and charger/gripper end to end

- [ ] **Sensors, end to end, on the real aircraft.** Test the mmWave radar and
      the cable camera through the perception chain to the conductor estimate
      and the power-line map, against a real cable or a mock-up:
  - the raw data rates;
  - the transforms (see C2);
  - the close-range detection (`min_point_dist`);
  - the estimates the cable landing uses;
  - that the GUI and the rosbags show all of it.
- [ ] **Charger/gripper, end to end, on the real aircraft.**
  - Open and close the gripper from the stack and the GUI.
  - Check the latch and status feedback, and the serial link at the agreed
    status rate (see C2).
  - Read the battery voltage and current.
  - Charge on a live or bench cable: start, current, end and thresholds.
  - Check the stack's recharge decisions against the readings.
  - Run the failure cases: a serial link loss, and a gripper that does not
    close.

### C7. Manual outdoor shake-down flight

- [ ] Fly the aircraft manually outdoors, safety pilot only, without the stack
      in control. The aim is to see whether the remaining glitches seen in the
      OptiTrack cage come from wall or ground effect there.
  - Fly with the `real` baseline.
  - Check the GNSS heading first (C3).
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

### C8. Two-radar data acquisition

A separate data-acquisition test, not part of the mission tests in C5 and D.

- [ ] Prepare data acquisition for the two-radar system:
  - both radars mounted, connected and running on the aircraft. The stack
    drives one mmWave sensor today: one `/tf/drone_to_mmwave` transform and
    one driver;
  - the second radar's transform measured on the airframe;
  - a recording of both radars' raw data with the pose, the transforms and
    the time sync;
  - the acquisition flights planned: profile, geometry, passes;
  - a way to start and stop a recording, ideally from a transmitter switch
    (C5);
  - a check after each flight that both streams are complete.
- [ ] Rehearse the acquisition on the bench, then in the OptiTrack lab where
      the cage allows, before the outdoor session.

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
  - `DIII-SDU-Group/III-Drone-ros2-ws#45`: the launch smoke test expects
    3 static TFs, but there are now 4–5. A red test.
  - `#15`–`#27` (`needs-triage`, May 2026): mostly delivered by later work.
    Triage and close them.
- **Legacy launch file.** `src/III-Drone-Core/launch/iii_drone.launch.py`
  includes a missing `sensors.launch.py` and comments out `control`.
  Supervision does not use it (`findings-risks-and-clarifications.md`). Remove
  it, or mark it legacy.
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
- **Paper figures.** Switch the wind figure from run 45 to run 47
  (`scripts/paper/sim_soak/runs.yaml`).
