# Field Test 2026-12-04

The first outdoor day. It holds the on-site checks moved here from the
[field readiness to-do](field-readiness-todo.md) on 2026-12-03, then the manual
shake-down flight (to-do C7). The stack is not in control of any flight today.
An RC safety pilot flies every flight.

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
- [ ] The field network (to-do C4): how the laptop reaches the Pi on site, or
      a decision to fly without the Pi on the network today. Without it,
      the flight data stays on the Pi and the PX4 logs on the SD card, and
      both are pulled back at the lab.
- [ ] The battery model (to-do C3): the baseline sets `UAVCAN_SUB_BAT` 2,
      which takes effect after a flight controller reboot. With props off,
      QGroundControl shows a plausible remaining charge at rest, and a
      temporarily raised `BAT_LOW_THR` raises the low-battery warning.
- [ ] Sensors mounted and verified in the lab (to-do C6): the mmWave radar
      and the cable camera publish at their expected rates, their transforms
      (`/tf/drone_to_mmwave` and the camera's) match the mounting, and their
      data is plausible (radar points at known distances, a focused camera
      image with sensible exposure). Record the rates and transforms.
- [ ] Charger/gripper connected and verified in the lab (to-do C6): the
      serial link and its status rate, gripper open and close from the stack
      and the GUI, the latch and status feedback, and the battery voltage and
      current it reports.
- [ ] Charged flight batteries, the transmitter (model "III2"), the laptop
      with QGroundControl and the telemetry radio, a tape measure, and a
      known bearing for the site (a map landmark, or a compass used away from
      the aircraft).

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
- [ ] Check `GPS_YAW_OFFSET` (0 in the baseline): the angle of the line from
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

- [ ] Both receivers have a fix and the GNSS heading is valid (QGroundControl
      shows a heading and no estimator warning; the moving-base link between
      the receivers is up).
- [ ] Point the nose at the known bearing: the displayed heading agrees.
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
      Position, Hold and Mission. Do not use the Mission position today: it
      starts the selected mission (III Mission).
- [ ] QGroundControl shows the battery voltage and remaining charge.
- [ ] Transmitter off with props off: QGroundControl reports the RC loss. The
      RC-loss action stays none (`NAV_RCL_ACT 0`), decided 2026-12-03.

## 3. Manual shake-down flight (to-do C7)

The aim is to see whether the glitches seen in the OptiTrack cage came from
wall or ground effect there. The pilot flies Position mode throughout.

- [ ] Take off and hover clear of ground effect (2 m or more) for about 30 s.
- [ ] Gentle translations forward, back, left and right.
- [ ] Yaw turns of 90° each way.
- [ ] A climb to a few metres higher and back.
- [ ] One hover near the ground (about 0.5 m) for comparison with the lab.
- [ ] Land, disarm, and note the flight's time and battery.

Land at once on persistent motor saturation, an oscillation, a heading jump, an
estimator warning, or a low-battery warning. Keep the flights short.

After each flight, pull it when the network allows:

```bash
iii flight-data pull --latest
```

Afterwards, compare the logs against the lab flights: motor-pair balance and
saturation, yaw torque, vibration, hover thrust (`hover_thrust_estimate`
against 0.80) and tracking errors. Fix any mechanical issue and fly again until
the logs are clean (to-do C7).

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
