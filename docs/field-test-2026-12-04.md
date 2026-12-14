# Field Test 2026-12-04

The first outdoor day, at a site with a power line where a cable landing is
allowed. It holds the on-site checks moved here from the
[field readiness to-do](field-readiness-todo.md) on 2026-12-03 and the flight
plan: a ladder of flights, each flown only when the one before it passed. The
power-line flights are gated (section 4); a cable landing happens only if every
gate is met.

Crew: an RC safety pilot (kill switch, mode switch, takes over at any time) and
an operator (GUI and CLI, records the results). Packs are recharged on site, so
the day is limited by time, not batteries. Wind limit: 5 m/s for every flight;
lower for a cable landing (gate L4).

Record every value in the [record](#record) table as it is measured, with its
evidence (photo, QGroundControl screenshot, or flight log name). After the day,
move the measured parameters into `deployment/px4/parameters/real.params` and
tick the matching to-do items.

## 1. Before leaving

These stay open in the to-do; today depends on them:

- [ ] The flight controller holds the `real` baseline and the Pi runs the
      `real` profile (to-do C3). The `opti_track` baseline disables GNSS
      (`SYS_HAS_GPS 0`, `EKF2_GPS_CTRL 0`), so it must not fly outdoors.
      Landed and disarmed:

      ```bash
      iii px4 param-baseline --profile real --host iii.local --dry-run
      iii px4 param-baseline --profile real --host iii.local
      ```

      The baseline also brings `MPC_THR_HOVER` 0.80.
- [x] 2026-12-03: The field network (to-do C4): the ground control
      station hotspot `SDU-GCS`; the Pi is provisioned for `real` on it
      (192.168.0.65) and the laptop reaches it. Internet is available on site.
- [ ] In the lab before leaving: gripper open and close from the stack and
      the GUI, and CLOSED on a conducting cable (gate for P3).
- [ ] Double-check the radar and gripper transforms against the mounting
      (gate L2).
      Radar (`/tf/drone_to_mmwave` = [x, y, z, yaw, pitch, roll]; drone frame x
      forward, y left, z up) with `iii viz` perception, Fixed Frame `drone`:
      a rod ~1 m above and to the RIGHT shows points above-right (−y); moving it
      FORWARD moves the points forward (+x), not sideways; a rod laid LEFT–RIGHT
      across the aircraft shows a line running left–right. A 90° rotation about
      the boresight would swap along/cross offsets and make `line_pid` correct the
      wrong way. Tape the radar offset from the flight controller (now −0.0375,
      −0.2, 0.04 m). Gripper (`/tf/drone_to_cable_gripper` [0, 0, 0.13, 90°, 0, 0]):
      latch point 0.13 m above the origin, slot running left–right.
- [ ] The `real` parameter review (to-do C2, gate L1), including the `real`
      cable take-off controller (gate L3), done together in the morning.
- [ ] Read the workstation SIM results (field missions, flight data, fault
      missions, inspection, landing at 1 Hz gripper status) before flying the
      stack (gate L3).
- [ ] The battery model (to-do C3): the baseline sets `UAVCAN_SUB_BAT` 2,
      which takes effect after a flight controller reboot. With props off,
      QGroundControl shows a plausible remaining charge at rest, and a
      temporarily raised `BAT_LOW_THR` raises the low-battery warning.
- [x] 2026-12-03: Sensors mounted and verified in the lab through the stack
      (`real`, nothing degraded): radar `/sensor/mmwave/points` 20.7 Hz
      (`points_full` 24 Hz), points at 0.25–3.46 m in frame `mmwave`, shown in
      RViz through `iii viz` (perception profile); camera 640×480 at 9.1 Hz;
      the perception chain active. The radar transform is not measured yet
      (gate L2).
- [x] 2026-12-03: Charger/gripper connected and verified in the lab through
      the stack: status at 1 Hz (the board's rate), battery 23.03 V against
      PX4's 23.09 V, gripper OPEN, charger DISABLED (off the cable). Not done:
      gripper open/close commands from the stack and the GUI, and the CLOSED
      status on a conducting cable (gate for P3).
- [ ] Charged flight batteries, the transmitter (model "III2"), the laptop
      with QGroundControl and the telemetry radio, a tape measure, and a
      known bearing for the site (a map landmark, or a compass used away from
      the aircraft).
- [ ] The GoPro is ready to film the flights: its SD card emptied (earlier
      footage copied off and verified first) or swapped for a blank one,
      formatted in the camera, the battery charged with a spare, the date and
      time set so the footage lines up with the flight logs, and a short test
      clip recorded and played back. Video is the only record of what the
      aircraft looked like in the air, so it covers every flight in the ladder
      and the power-line flights.

III keeps running after each flight; the flight data system records every
flight and leaves its PX4 log on PX4's SD card (`iii flight-data status`
shows it "on PX4"). Pull with `iii flight-data pull --latest` between flights
when needed (disarmed and landed: arming is refused while the PX4 log
downloads) and `iii flight-data pull --all` at the end of the day; check that
each pull report ends OK.

## 2. On site, disarmed

### 2.1 GNSS antenna and IMU offsets

- [ ] Measure, in metres from the centre of gravity, with X forward, Y right
      and Z down:
  - `EKF2_GPS_POS_X/Y/Z`: the midpoint of the two GNSS antennas;
  - `EKF2_IMU_POS_X/Y/Z`: the flight controller's IMU.
- [x] 2026-12-08: Check `GPS_YAW_OFFSET` (0 in the baseline): the angle of the line from
      the moving-base antenna to the rover antenna, against the aircraft's
      forward axis. 0 means the rover antenna sits straight ahead of the
      moving base.
- [ ] Set the measured values in QGroundControl and reboot the flight
      controller. The baseline holds none of the offsets yet, so the next
      `param-baseline` run does not undo them; add them to the `real`
      baseline after the day.

### 2.2 Dual-RTK heading

The `real` baseline turns the magnetometer off (`EKF2_MAG_TYPE 5`) and fuses
the GNSS heading (`EKF2_GPS_CTRL 15`, moving base). A wrong or missing heading
has no magnetometer fallback.

- [x] 2026-12-08: Both receivers have a fix and the GNSS heading is valid (QGroundControl
      shows a heading and no estimator warning; the moving-base link between
      the receivers is up).
- [x] 2026-12-08: Point the nose at the known bearing: the displayed heading agrees.
      Turn the aircraft by hand in 90° steps: the heading follows each step.
- [ ] Stop if the heading is invalid, jumps, or is off by more than a few
      degrees. Do not fly on a heading you cannot confirm.

### 2.3 Outdoor geofence

The lab flew without one, and no baseline holds a geofence. Decide on site,
and set it in QGroundControl:

- [ ] none (the safety pilot is the backstop, as in the lab); or
- [ ] a cylinder around home: `GF_MAX_HOR_DIST` and `GF_MAX_VER_DIST` sized
      to the site, with `GF_ACTION` 1 (warning only) or 2 (Hold). On a breach
      Hold takes control from the pilot's mode; the pilot gets it back by
      switching mode.

Record the decision and the values.

### 2.4 Before the first arming

- [ ] Props off: the kill switch stops the motors, and the mode switch selects
      Position, Hold and Mission. The Mission position starts the selected
      mission (III Mission) once armed: use it only in F5.
- [ ] QGroundControl shows the battery voltage and remaining charge.
- [ ] Transmitter off with props off: QGroundControl reports the RC loss. The
      RC-loss action stays none (`NAV_RCL_ACT 0`), decided 2026-12-03.

## 3. Flight ladder

### Rules for every flight

- Every autonomous test is a registered mission: select it on the ground
  (`iii mission select <id>`), start it from the GUI or the RC switch's
  Mission position, end it with Hold. The operator-driven tests (F2–F4) use
  GUI custom operations.

- Before arming: `iii system status` shows `real`, booted and started, and no
  DEGRADED entity the flight needs; QGroundControl shows a valid GNSS heading
  and no estimator warning; wind at or below 5 m/s.
- Before arming, PX4 must not still show Custom Operation: a landing commanded
  from Custom Operation leaves it selected after the disarm, and armed on the
  ground it spools the motors to hold a ground-level setpoint. The GUI and
  `iii` refuse to arm then; the RC switch and QGroundControl do not, so
  select Position or Hold first.
- After landing: `iii flight-data pull --latest`; the pull report ends OK.
  Note the flight's id, time and battery in the [record](#record).
- **Stop** (the pilot takes over, lands; we analyse before flying again) on:
  an estimator warning or heading jump, oscillation or lasting motor
  saturation, a lost GUI or telemetry link, wind above the limit, a
  low-battery warning, or any surprise.
- The pilot may take over at any time; that ends the flight's test, not the
  day.

### F0. After the motor rebuild: geometry, motors and autotune

The rebuild of December 2026 put new motors and propellers on, facing down
(under the arms). That changes the rotor height, the centre of gravity and
the inertia. The current rate and attitude gains were tuned on the old motors
(on 12-04: roll rate P 0.31 / I 0.41, pitch rate P 0.18 / I 0.20, yaw rate
P 0.17 / I 0.18; attitude P roll 3.0, pitch 5.2, yaw 5.6). The new motors make
far more thrust per command (hover thrust 0.80 → about 0.45), which raises
the loop gain, so the old gains may now oscillate: fly the first hover ready
to take over, then autotune. Do F0 once before the rest of the ladder.

On the ground, props off:

- [ ] Find the new centre of gravity (for example by hanging the aircraft from
      two points, or balancing it along both axes).
- [x] 2026-12-07 (IMU 0.02/0/+0.08, below the CG, confirmed 2026-12-08; GPS 1 antenna 0.24/0/−0.30): Measure from the centre of gravity, in metres, x forward, y right,
      z down (above the CG is negative): the flight controller's IMU, the
      primary GNSS antenna, and the rotors' height. In QGroundControl, set
      `EKF2_IMU_POS_X/Y/Z`, `EKF2_GPS_POS_X/Y/Z` and `CA_ROTOR0..3_PZ`
      (positive: the rotors sit below the CG). Leave `CA_ROTOR0..3_AX/AY/AZ`
      at 0, 0, −1: the thrust still points up. For `opti_track`, set
      `EKF2_EV_POS_X/Y/Z` too, if the rigid body's origin is not the CG.
- [ ] Spin direction seen from above: M1 (front right) and M2 (rear left) turn
      counter-clockwise, M3 (front left) and M4 (rear right) clockwise, with
      the matching pusher propellers. A motor mounted upside down turns the
      other way on the same wiring, so set the direction on the ESC (or swap
      two motor wires). It must match `CA_ROTOR0..3_KM` (+0.05 for M1 and M2,
      −0.05 for M3 and M4), or yaw is inverted.
- [ ] QGroundControl's actuator test, watched from above: MAIN1 spins M4,
      MAIN2 M2, MAIN3 M1, MAIN4 M3, each in its direction. Calibrate the ESCs
      to 1100–1980 µs if the new ESCs need it.
- [ ] Reboot the flight controller.

In the air:

- [ ] Short manual hover in Position at 2 m or more (about 30 s), land.
      `iii flight-data pull --latest`, or pull the PX4 log by its time when
      III was not booted. Check motor balance, saturation, vibration and
      `hover_thrust_estimate` before going on, and set `MPC_THR_HOVER` to the
      estimate.
- [ ] Autotune, on a calm day, at a few metres with space all around:
      `MC_AT_EN` 1, Position mode, start it from QGroundControl (Vehicle Setup →
      PID Tuning → Autotune) or the transmitter switch it is mapped to. It
      excites roll, pitch and yaw in turn. The pilot stays on the sticks and
      takes over on anything unexpected. Accept the proposed gains after
      landing.
- [ ] Verification hover with gentle stick inputs on each axis: no
      oscillation, no lasting motor saturation. Pull the log and compare.

Then take the result into the baselines (it only reads the flight controller):

```bash
iii px4 param-baseline --profile real --adopt --add EKF2_IMU_POS_X --add EKF2_IMU_POS_Y --add EKF2_IMU_POS_Z --add EKF2_GPS_POS_X --add EKF2_GPS_POS_Y --add EKF2_GPS_POS_Z --add CA_ROTOR0_PZ --add CA_ROTOR1_PZ --add CA_ROTOR2_PZ --add CA_ROTOR3_PZ --add MC_ROLLRATE_P --add MC_ROLLRATE_I --add MC_ROLLRATE_D --add MC_ROLLRATE_K --add MC_PITCHRATE_P --add MC_PITCHRATE_I --add MC_PITCHRATE_D --add MC_PITCHRATE_K --add MC_YAWRATE_P --add MC_YAWRATE_I --add MC_YAWRATE_K --add MC_ROLL_P --add MC_PITCH_P --add MC_YAW_P --snapshot --dry-run
```

`--add` affects only the named profile: run it for `opti_track` as well (with
`EKF2_EV_POS_*` instead of the GNSS antenna). Review `git diff
deployment/px4`, run `scripts/workspace/test_px4_baselines.py`, commit, and
`iii deploy dev` so the Pi checks the flight controller against the new
baseline.

Pass: the actuator test matches, the autotune completes on all three axes, and
the verification hover is steady with the motors balanced.

### F1. Manual shake-down (to-do C7)

Pilot, Position mode; the stack only records. The aim is to see whether the
glitches seen in the OptiTrack cage came from wall or ground effect there.

- [ ] Take off and hover clear of ground effect (2 m or more) for about 30 s.
- [ ] Gentle translations forward, back, left and right.
- [ ] Yaw turns of 90° each way.
- [ ] A climb to a few metres higher and back.
- [ ] One hover near the ground (about 0.5 m) for comparison with the lab.
- [ ] Land, disarm.

Pass: no lasting motor saturation, a steady heading, hover thrust close to
`MPC_THR_HOVER` (set in F0), and a pull report that ends OK. Afterwards, compare the logs against the
lab flights: motor-pair balance and saturation, yaw torque, vibration, hover
thrust (`hover_thrust_estimate` against `MPC_THR_HOVER`) and tracking errors. Fix any
mechanical issue and fly F1 again until the logs are clean.

### F2. GUI custom operations

The pilot takes off and hovers at about 3 m in Position; the operator then
runs, one at a time, from the GUI:

- [x] 2026-12-08: Hover.
- [x] 2026-12-08: Fly to position, frame `drone`: x +1 m, then x −1 m.
- [x] 2026-12-08: Fly to position, frame `world`: a point 2 m from the current position at
      3 m height.
- [x] 2026-12-08: A yaw step of 90°.
- [x] 2026-12-08: Hold.
- [x] 2026-12-08: Land from the GUI.

Pass: every operation ends where it was commanded (within about 0.3 m), and
the GUI's position and heading match what the pilot sees.

### F3. Takeover

From an F2-style hover under a custom operation:

- [x] 2026-12-08: The pilot moves a stick: control returns to the pilot at once.
- [x] 2026-12-08: Again, with the mode switch (Position).
- [x] 2026-12-08: Global Hold from the GUI: the aircraft holds.
- [x] 2026-12-08: Close the browser during an operation: the lease expires and the
      aircraft holds.

Pass: every takeover is immediate and the aircraft never moves unexpectedly.

Also flown 2026-12-08 after F3: a pilot-flown cable landing and take-off
(manual, no stack control of the landing).

### F4. GUI take-off and landing

- [ ] From the ground: GUI take-off to 2.5 m (`MIS_TAKEOFF_ALT` in the `real`
      baseline), hover 10 s, GUI land.

Pass: a clean take-off and landing, close to the take-off point.

### F5. `field-hover`

Select it on the ground: `iii mission select field-hover`.

- [ ] Started from the GUI while hovering at about 3 m; end it with Hold.
- [ ] Started with the RC switch's Mission position while hovering; end it
      with Hold.

Pass: it holds about 3 m above the take-off point in both cases, and Hold
ends it at once.

### F6. `field-maneuvers`

- [x] 2026-12-08 (flight `2026-12-08_13-25-46Z`): Started from the GUI while hovering.
      All 14 fly-to-position targets and both waypoint paths completed, all
      within 2.5 m; slow to finish each target (see the arrival threshold in
      the tuning section).

Pass: each target reached, all within 2.5 m of the origin, without overshoot.

### F7. `field-cycle`

- [ ] Started on the ground from the GUI: take-off to 3 m, hover; send Proceed;
      the 2 m shuttle; landing at the take-off point.
- [ ] Again without Proceed: it lands after 60 s, skipping the shuttle.

### F8. `field-mode-loop`

- [ ] Several laps; end it once from the GUI.
- [ ] Again; end it once by the pilot (stick or mode switch).

Pass: clean hand-overs between the modes and back to the pilot.

### F9. Endurance

- [ ] One hover (pilot or `field-hover`) until PX4's low-battery warning.

Mission: `field-endurance-hover` takes off to 3 m (unless airborne), hovers
3 m above the take-off point until PX4's low-battery warning (at most 30 min)
and lands there.

Record: the flight time per pack, the level at which the warning came, and
PX4's battery voltage against the charger/gripper's reading.

## 4. Power line (gated)

Each stage only after the one before it passed. The stack is in control only
where stated.

### P1. Perception pass (pilot)

- [ ] Before flying, with live visualization (`iii viz start perception` on
      the Pi, `iii viz open perception` on the laptop): radar points and the
      camera image plausible. Stop forwarding before take-off.
- [ ] The pilot flies a slow pass along and below the line, at the
      clearance the operator states (at least 2 m below the lowest
      conductor), and holds a hover below it for 30 s.

Pass (from the pulled bag): the radar sees the conductors at the expected
range, the camera's line direction follows the line, and the power-line map
places the conductors where they are.

### P2. Overview, pylon capture and activation (stack, no contact)

- [ ] The inspection mission's manual overview capture and pylon capture.
- [ ] Activation geometry from the GUI: a start from a valid position is
      accepted; one from an invalid position (outside the corridor, too
      close) is refused with its reason.
- [ ] An approach to hover below the target conductor at a safe distance,
      then the pilot takes over.

Mission for the approach: `powerline-approach-experimental` (after the
captures): Reach Cable's approach up to the hover 1.5 m below the target
conductor, then Hold; no gripper command, no landing.

Pass: captures complete, the accepted and refused starts match the geometry,
and the approach ends below the conductor where planned.

Note (after the 2026-12-08 P2 flight, which yawed 176 degrees at the sensing
position): the sensing-position turn is now at most 90 degrees. The aircraft
turns to whichever of facing the conductor and facing away from it is nearer
its start heading; nothing on it must face the conductor. Since 2026-12-09
the turn is flown along the last segment of the single blended approach path
(`follow_departure_route_to_sensing_position`, no stop at the corridor
boundary); check the mission log's `raw_cable_facing_yaw` / `cable_facing_yaw`.
Not SIM-qualified yet.

### P3. Cable landing and take-off (only when every gate holds)

Gates, all required:

- [ ] L1: the `real` parameter review (to-do C2) is done, including the
      V-gate, the landing margins and the mapper gates.
- [ ] L2: the radar and gripper transforms are measured on the aircraft and set.
- [ ] L3: the cable landing and take-off are re-qualified in SIM with the
      gripper status at 1 Hz, and the `real` cable take-off runs the
      qualified controller (to-do C1, C2).
- [ ] L4: wind below the landing's qualified limit (the SIM soaks aborted at
      1.75 m/s; confirm the limit before the day).
- [ ] L5: P1 and P2 passed today.

Then:

- [ ] One cable landing; the gripper closes on the conductor (status CLOSED);
      the stack holds on the cable.
- [ ] Charger reading while on the cable.
- [ ] Cable take-off (Leave cable): the release and the climb clear of the
      line.

Mission: `reach-charge-leave-experimental` (Reach Cable, Cable Charging,
Leave Cable, then Hold); Leave cable from the GUI ends the charge.

Stop at once and let the pilot take over on any oscillation under the line,
a perception estimate that jumps, or the gripper not reporting CLOSED within
the expected time (up to about 1 s at the board's 1 Hz status).

### P4. Fallback exercises (fault-injection missions)

One dedicated mission per fallback path of the inspection mission. Each
injects the fault that triggers its fallback (software only, bounded in time,
cleared by Hold or the end of the mission) and checks that the mission takes
the fallback and ends in its designed safe state. The missions, their
injected faults and pass criteria are listed in the
[fault-injection catalogue](#fault-injection-catalogue). Same gates as P3 for
every exercise that lands on the cable.

- [ ] Each exercise once; the pilot takes over on anything outside the
      expected fallback.

### P5. Full inspection mission (the main test)

`inspection-production`, started from the GUI at the inspection start. It
repeats the inspection path until a recharge is due, lands on the cable,
charges, leaves and resumes.

- [ ] As many laps and as many recharge cycles (land, charge, leave, resume)
      as the day allows, across several packs; also once with a manual
      recharge request (Recharge now) and with Stay/Leave cable.

Record per run: laps, recharge cycles, aborts and retries (with reasons),
time on the cable, and the flight ids.

### Fault-injection catalogue

Each mission's first mode arms its faults, holds 3 s and hands over to the
production modes (byte-identical trees). Start the inspection exercises at
the inspection start and the cable exercises where Reach Cable starts, from a
steady hover; end each with Hold. The faults apply only in the mode named,
last at most 900 s and are cleared when the run ends. They need the Mission
and Core packages of 2026-12-04 afternoon on the Pi (gripper safety and the
three gripper exercises: `iii deploy dev --build`). Contact: "yes" needs the P3 gates; "no" needs the P2 gates.

| Mission | Fallback path | Injected fault | Expected behaviour | Pass |
| --- | --- | --- | --- | --- |
| `fault-start-state-retry` | Inspection start-state retry (10 tries, 0.5 s) | Vehicle state withheld for the first 5 reads | Start state stored on the 6th try; the inspection flies on | Inspection starts within about 5 s; no contact |
| `fault-battery-topic-missing` | Stale/missing charger voltage (battery check retries) | Charger voltage withheld from 30 s into the inspection until 150 s after arming | ERROR "No charger battery voltage received"; no recharge; inspection continues; voltage returns | No recharge starts; logs show the error; no contact |
| `fault-battery-low-recharge` | Battery-low recharge, Stay, Leave, inspection resume | 10 V charger voltage 60 s into the inspection; Stay after 1 s and Leave after 45 s on the cable | Recharge reason battery_low, landing, stays despite a full charger until Leave, take-off, inspection resumes from its resume point | One full cycle; resume where it left; contact: yes |
| `fault-manual-recharge` | Manual recharge (Recharge now), Leave | Recharge now 60 s into the inspection; Leave after 30 s on the cable | Recharge reason manual_trigger, landing, stays until Leave, take-off, inspection resumes | One full cycle; contact: yes |
| `fault-charger-status-missing` | Charger status missing on the cable (no timeout) | Battery-low trigger as above; charger status withheld on the cable; Leave after 60 s | WARN "Waiting for charger status" every 5 s; stays until Leave; take-off; inspection resumes | Leaves only on Leave; contact: yes |
| `fault-powerline-not-detected` | Line detection retries (24 checks 1 s apart under a hover hold) | Live line detection withheld in Reach Cable | Hover at the sensing position, 24 failed checks, no landing attempt; the release decision finds the board OPEN, the gripper is commanded open (it already is), mode fails, Hold there | Hold below the line, no approach; contact: no |
| `fault-cable-yaw-unsettled` | Cable-yaw perception recovery (3 tries) | Live cable yaw never settles | 3 × (5 s of unsettled yaw, mapper reset, hover hold, re-detection), then the first attempt fails before its approach (no further attempt), the release decision opens the gripper (board OPEN), Hold at the sensing position | Three recoveries, then Hold; contact: no |
| `fault-cable-landing-abort` | Retries exhausted (`/behavior/cable_landing_max_attempts`, default 3): release decision, return to the staging position, hand-over there | Every landing reported accepted then aborted (no landing goal sent) | First attempt: approach to 1.5 m below the conductor; each attempt: verified close, abort, release decision (board OPEN), gripper opened, release confirmed; the next attempt flies back to the staging position (FlyToObject); after the last, back to the staging position and Hold there | All attempts, no climb toward the conductor, gripper OPEN, Hold at the staging position; contact: no |
| `fault-cable-takeoff-retry` | Cable take-off retry (3 tries, 0.5 s apart, after the board confirmed the release) | Leave after 20 s on the cable; first CableTakeoff rejected (no goal sent) | Push, gripper opens, first take-off rejected, retry takes off, return to the start, Hold | Clean release on the second try; contact: yes |
| `fault-gripper-close-not-sent` | Close verification before a landing | Gripper close reported sent but never sent; start with the gripper commanded OPEN | Approach to 1.5 m below the conductor, VerifyGripperCommanded fails after 3 s, no CableLanding goal and no further attempt, the release decision finds the board OPEN, gripper stays OPEN, Hold below the line | No climb toward the conductor, Hold; contact: no |
| `fault-release-confirm-timeout` | Release deadline after a failed cable landing (`/behavior/cable_landing_release_confirm_timeout_s`, 5 s) | The first landing reported accepted then aborted (no goal sent); the release decision sees neither the board's OPEN nor PX4's own-thrust hover | Approach to 1.5 m below the conductor, verified close, abort, the decision waits 5 s, the gripper is NOT opened, no further attempt, Hold there | One attempt, gripper still commanded CLOSE, Hold at the staging position; end with Open from the GUI, then Land; contact: no |
| `fault-open-confirm-timeout` | OPEN confirmation after a failed cable landing (`cable_landing_release_confirm_timeout_s`) | The first landing reported accepted then aborted (no goal sent); the board's release confirmation is not seen | Approach, verified close, abort, release decision (board OPEN), gripper commanded OPEN, no confirmation within 5 s, no return to the staging position, no further attempt, Hold there | One attempt, gripper commanded OPEN, Hold at the staging position; contact: no |
| `fault-cable-push-failed` | Failed Leave Cable push: stay latched, PX4 Land on the cable | Leave after 20 s on the cable; the release gate reports the push failed | Close re-sent, fresh latched CLOSED verified, PX4 Land on the cable, disarmed once PX4 reports landed (PX4's land detector or Leave Cable's non-forced disarm, which PX4 accepts only when landed; in SIM the mission's disarm comes first); Leave Cable fails | Gripper never opens; vehicle disarmed on the cable; take it off by hand afterwards (the GUI's Open is the operator override and releases the gripper at once: only with the pilot ready); contact: yes |
| `fault-release-thrust-drop` | Post-release guard until CableTakeoff is accepted | Leave after 20 s on the cable; PX4 thrust reported below 0.8× hover after OPEN | Take-off halted, gripper re-closed (re-latches against the conductor), Hold, nothing disarms | Gripper re-latched, Hold on the cable; recover with Land in QGC (lands on the cable, disarms); contact: yes |

A cable exercise whose 900 s window ends before its fault is used runs
production behaviour (a no-contact exercise could then land): the pilot takes
over if the vehicle climbs toward the conductor. An injected Leave that does
not come in time is replaced by Leave cable from the GUI.

Not exercised by injection: the arm and disarm retries on the cable, the
PX4-airborne check, a failed gripper open command, PX4 failsafes, and Core's own landing aborts
(V-gate, above-target, safety-zone and target-loss checks). These would touch
arming or a safety check, or leave the aircraft on the conductor.

## RTK base and overviews

- [ ] The RTK base (corrections through QGroundControl) surveys itself in each
      session: keep it at one fixed spot for the whole test, and wait for the
      survey-in and RTK fixed in QGroundControl before capturing.
- [ ] An overview is valid only for the base session it was captured in:
      capture the power-line overview and both pylons after the base survey-in,
      and recapture after any base move or new survey-in (every session/day).

## Parameter tuning in the field

Parameters set in the 2026-12-04 review that must be tuned on site:

- [ ] `/perception/pl_mapper/min_point_dist` (now 0.25 m): the closest distance
      at which the radar still reports the conductor cleanly, and where airframe
      returns start (watch `iii viz` perception while approaching the line).
- [ ] `/perception/pl_mapper/strict_min_point_dist`: keep it about 0.15 m above
      `min_point_dist` (closer, a tracked conductor would age out at contact);
      check that the target line is not dropped in the last part of the ascent.
- [ ] `/control/maneuver_controller/controlled_cancel_velocity_threshold_m_s`
      (0.25): raise it if the log shows "Holding terminal stop" with speeds just
      above the limit (cancels and hand-overs stalling in wind); lower it if
      hand-overs happen while the aircraft still visibly moves.
- [ ] `/control/maneuver_controller/cable_landing_max_initial_distance_error`
      (0.5 m): if landings are refused with "Initial distance error is too large"
      in a steady hover, check the target estimate before loosening it.
- [ ] `/control/maneuver_controller/cable_landing_safety_margin_max_negative_vertical_distance`
      (0.1 m): watch for "Above-target distance violated" right after contact
      (the conductor gives under the push while waiting for CLOSED at 1 Hz).
- [ ] Gripper V-gate (`cable_landing_gripper_v_gate_apex_z`,
      `_half_width_at_reference_z`, `_violation_grace_s`): measure the gripper
      mouth (half-width at capture height, depth to where its sides meet) and
      set apex/half-width from it with ~1 cm margin; tune the grace from the
      log (aborts from single-frame line-estimate jumps → longer; real lateral
      misses must still abort before the gripper side reaches the conductor).
- [ ] `line_pid` (lines 93–110: ascent velocity 0.20 m/s, cross/yaw gains and
      limits): tune from the first real landings' logs and bags (sideways
      oscillation → more damping or less gain; sluggish correction in wind →
      more gain). Do not change before a real ascent has been seen.
- [ ] `/mission/manual_stick_input_threshold` (kept 0.35, previously tuned):
      PX4's own stick override is at 30 % (`COM_RC_STICK_OV`), so stick takeovers
      between 30 % and 35 % are PX4's mode switch, not the stack's ordered
      mission exit. Check in F3/F8 that takeovers end the mission cleanly; lower
      below 0.3 if they don't, raise only if missions end from unintended touches.
- [ ] `/inspection_demo/battery_voltage_threshold_v` (23.0 V, charger/gripper
      board, loaded): from F9 (endurance) record the board voltage against
      hover thrust; set the threshold where hover thrust is still ≤ ~0.85, so the
      recharge cable landing (push up to 1.3 × hover, capped at 0.95) has margin.
- [ ] Transforms (`/tf/drone_to_mmwave`, `/tf/drone_to_cable_gripper`), kept as
      they are: verify with the bench check in section 1 before the first
      landing; correct the radar's yaw/roll if the points appear rotated 90°
      about the vertical, and the offsets from the taped measurement.
- [ ] Perception in general (`pl_mapper` field of view, strict cone, ageing and
      line matching; `hough_transformer` thresholds): watch `iii viz`
      perception during P1/P2 and tune if target lines drop out near the edge
      of the radar's view, false lines appear, or the match to the overview is
      unstable.

- [ ] Arrival threshold `/control/maneuver_controller/reached_position_euclidean_distance_threshold`
      (set to 0.2 m for `real` on 2026-12-08, was 0.1 m; `reached_yaw_error_threshold` 0.087 rad = 5°). F6 on 2026-12-08
      (flight `2026-12-08_13-25-46Z`): the references arrived on time, but the
      aircraft often trailed by 0.13–0.30 m (yaw steps: 0.15–0.30 m drift
      during the turn), then took up to 4–5 s to come inside 0.1 m: 31 s of
      the 121 s spent in fly-to-position. Position error to PX4's setpoint:
      median 0.08 m, 95 % 0.17 m, max 0.31 m; speed at most 0.57 m/s. Autotune
      first (the scaled-down rate gains make the tracking loose), then decide
      whether 0.15–0.2 m suits outdoor flight. Cable landing has its own
      threshold (`cable_landing_reached_position_euclidean_distance_threshold`).
- [ ] PL mapper grouping (`/perception/pl_mapper/point_cluster_radius` 0.6 m,
      `/perception/pl_mapper/new_line_exclusion_radius` 1.0 m, added
      2026-12-08 against duplicate lines next to real cables; see
      [the association](core-control-perception.md#61-pl-mapper-one-radar-scan-to-the-tracked-lines)).
      In P1/P2, watch `iii viz` perception: each conductor must show **one**
      line, and no second line may appear or stay within about 1 m of it. A real
      neighbouring conductor must still get its own line. If duplicates remain,
      raise `point_cluster_radius` towards 0.8 m (the largest spread of one
      conductor in the 12-04/12-08 bags). If two real conductors become one
      line, or a neighbour never appears, lower both radii below half and below
      the full phase spacing. 0 disables each one (the behaviour before).
      Changeable at runtime; record the values and the line's phase spacing.
- [ ] Radar tilt in `/tf/drone_to_mmwave` (the pitch entry; 0.0524 rad = 3°
      was an estimate of the radar's few-degree roll about the drone's x axis).
      Set to 0 on 2026-12-09: the digital-twin mount fit of the 2026-12-08
      flights gives −0.6° ± 2.6° without the F6 flight (older radar
      configuration), and the mapper's line heights show no dependence on a
      line's sideways offset ([digital-twin-replay.md](digital-twin-replay.md)).
      Still measure it (inclinometer on the radar face against the level top
      plate). The rest of the transform was measured from the CG on 2026-12-07.

## Record

| Item | Value | Evidence |
| --- | --- | --- |
| `EKF2_GPS_POS_X/Y/Z` (m) |  |  |
| `EKF2_IMU_POS_X/Y/Z` (m) |  |  |
| `GPS_YAW_OFFSET` (°) |  |  |
| GNSS heading against the known bearing |  |  |
| Geofence decision and values |  |  |
| Battery remaining at rest and in hover (`UAVCAN_SUB_BAT` 2) |  |  |
| Flights flown (time, battery, log names) |  |  |
| Hover thrust outdoors |  |  |
| Observations from the shake-down |  |  |
| F2–F8 results (pass/stop, flight ids) |  |  |
| Endurance: flight time per pack, low-battery level |  |  |
| P1–P3 results (pass/stop, flight ids) |  |  |
| P4 fallback exercises (pass/stop per mission) |  |  |
| P5 inspection: laps, recharge cycles, aborts, flight ids |  |  |
