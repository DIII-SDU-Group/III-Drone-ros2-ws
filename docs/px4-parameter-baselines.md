# PX4 Parameter Baselines

Each aircraft profile relies on a set of PX4 parameters: the baseline of that
profile. Each baseline lives standalone in its own parameter file under
`deployment/px4/parameters`; nothing that applies or checks parameters holds
values of its own.

| Profile | File | What it holds |
| --- | --- | --- |
| `hil` | [`hil.params`](../deployment/px4/parameters/hil.params) | Ethernet transport to the Pi on the HIL ports (DDS UDP 8889, MAVLink UDP 14542). The physical flight controller does not fly in HIL. |
| `opti_track` | [`opti_track.params`](../deployment/px4/parameters/opti_track.params) | Ethernet transport on the aircraft ports (DDS UDP 8888, MAVLink UDP 14540, stack DDS domain), the vision-only estimator and the lab failsafes. |
| `real` | [`real.params`](../deployment/px4/parameters/real.params) | The same transport, the two RTK GNSS receivers, the GNSS/barometer estimator with GNSS heading, and the outdoor failsafes. |

The files are QGroundControl parameter files: tab-separated `MAV ID`,
`COMPONENT ID`, `PARAM NAME`, `VALUE`, `TYPE` rows (type 6 is INT32, 9 is
REAL32) and `#` comment lines that explain each group. QGroundControl can load
them too (Parameters, Tools, Load from file), followed by a reboot of the
flight controller.

The `real` baseline holds every parameter the `opti_track` baseline changes,
so applying it after a lab session restores the outdoor estimator and
failsafes. Its values other than the transport and `EKF2_GPS_CTRL` are the
commissioned flight controller's own: the parameter snapshot of 2026-09-04,
which the flight controller still held unchanged on 2026-10-07. The two
receivers work as moving base and rover (`GPS_UBX_MODE 1`) and are blended for
position. `EKF2_GPS_CTRL` is 15, set during assembly on 2026-10-09, so the
GNSS heading is fused as well; the commissioned value was 7, with the heading
from the magnetometer alone. The outdoor review of the same day turned
magnetometer fusion off (`EKF2_MAG_TYPE 5`, because of the field near
energised conductors), made a critical battery land (`COM_LOW_BAT_ACT 2`),
denied arming on a failing GNSS check (`COM_ARM_WO_GPS 0`) and lowered the
speed limits to 5 m/s horizontally and 2 m/s upwards.

The complete commissioned parameter set, all 1155 parameters including this
airframe's calibration and tuning, is tracked as a reference in
[`deployment/px4/snapshots/real-commissioned-2026-09-04.params`](../deployment/px4/snapshots/real-commissioned-2026-09-04.params).
Nothing applies it and nothing is checked against it: it is the record the
`real` baseline is drawn from and the place to look up any other original
value. It predates the Ethernet transport, so its transport parameters hold
the earlier values.

The parameter set after assembly, with the motor outputs, the RC transmitter
and the `real` baseline's values, is tracked the same way in
[`deployment/px4/snapshots/assembly-2026-10-09.params`](../deployment/px4/snapshots/assembly-2026-10-09.params).

Both aircraft baselines also hold the configuration that is the same indoors
and outdoors: the airframe and rotor geometry, the motor outputs and their PWM
range, the RC stick, kill-switch and flight-mode mapping with
`COM_RC_IN_MODE 0` (RC transmitter only), arming and auto-disarm, the battery
levels, the Pi links, and the telemetry radio's port and baud rate
(`MAV_0_CONFIG`, `SER_TEL1_BAUD`). They differ in the estimator, the
failsafes and the speed limits: `opti_track` caps PX4 at 1.5 m/s horizontally
and 1.0 m/s vertically for the cage, above the 0.45 m/s the stack commands at
most (`interpolation_max_velocity_m_s`), and `real` allows 5 m/s
horizontally, 2 m/s up and 1.5 m/s down. `opti_track` also limits the tilt to
25 degrees in position-controlled modes and 20 degrees on the pilot's sticks
in Altitude mode, where `real` holds 30 and 25 degrees (lowered from the
commissioned 45 and 35 on 2026-12-03 for the hover thrust of 0.80).

Deliberately outside every baseline: sensor and RC calibration, tuning and the
geofence. Both baselines hold the airframe's measured `MPC_THR_HOVER` (0.80,
from the steady hovers of 2026-12-01 to 2026-12-03), and `opti_track` holds the measured
`EKF2_EV_DELAY` (15 ms); after a payload or battery change, re-measure and
update both baselines and QGroundControl. A parameter in a
baseline is held to its exact value at boot, so a baseline holds configuration,
not values tuned in the field. To track more parameters, add rows to the file.

`UXRCE_DDS_DOM_ID` is held to the stack ROS domain provisioned on the Pi
(`ROS_DOMAIN_ID` in `/etc/iii/runtime.env`), not to the value in the file.

## Apply a baseline

Run from the workspace on the ground computer, with the aircraft disarmed and
no propulsion battery connected:

```bash
iii px4 param-baseline --profile opti_track --host <pi> --dry-run
iii px4 param-baseline --profile opti_track --host <pi>
```

The command reads the flight controller's parameters, shows every parameter
that differs, and asks for confirmation (`--confirm` in scripts). It then
writes only those parameters, reboots the flight controller, and reads them
back. A flight controller that already matches is left alone and not rebooted.
`--dry-run` only shows the difference.

It refuses unless PX4 itself reports disarmed and landed.

It reaches the flight controller in one of two ways:

1. **Through the Pi**, when the Pi is provisioned for the same profile and its
   Runtime API has a live MAVLink link to PX4. The Runtime API owns the Pi's
   MAVLink port, so the parameters go through it.
2. **Over USB from the ground computer**, otherwise: for example the first
   time, when the flight controller still carries another profile's transport,
   or for `hil`, where the Pi's MAVLink link is the simulated PX4. Connect the
   flight controller's USB port to the ground computer; the device is found
   under `/dev/serial/by-id/*PX4*` (`--usb-device` overrides it), and
   QGroundControl must not hold the port. On this path the stack domain comes
   from the Pi when it is reachable and otherwise from the file;
   `--ros-domain-id` overrides it.

With neither path the command fails and names both reasons. `iii deploy dev`
and `iii host provision` never write PX4 parameters.

## Reboot the flight controller

Some parameters take effect only after a reboot of the flight controller, for
example `UAVCAN_SUB_BAT`, or the offsets set in QGroundControl on site.
`iii px4 reboot` reboots it through the Pi, without QGroundControl or a power
cycle:

```bash
iii px4 reboot --host <pi> --dry-run      # would it go ahead? nothing is sent
iii px4 reboot --host <pi>
iii px4 reboot --host <pi> --restart-iii  # III running: stop it, reboot, start it again
```

The Pi's system daemon owns the PX4 link (`iii-px4-link`), so it sends the
reboot through that link (MAVSDK `Action.reboot`,
`MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN`). The command asks the Pi's Runtime API
(`POST /cli/px4/reboot`), which passes the request on to the daemon. It
refuses (exit 20) and names the reason and the way to resolve it, unless all
of these hold, read on the Pi right before sending:

- PX4 reports the aircraft disarmed and landed, and the Runtime API's vehicle
  state agrees. `--force` proceeds only when that state cannot be read (PX4
  has not reported it, or the Runtime API's sources are stale or disagree).
  It never proceeds when the aircraft reads armed or in flight, and never
  without a PX4 heartbeat on the link: then nothing can carry the reboot.
- No mission or custom operation is active.
- The cable hold does not hold: the gripper does not report CLOSED, Core does
  not report the aircraft on the cable and no cable mission mode runs
  ([charger/gripper safety](charger-gripper-safety.md)). Neither `--force`
  nor `--restart-iii` overrides this; the parameter baseline's reboot is
  refused the same way.
- No PX4 log is downloading (`iii flight-data pull`), and no
  `iii px4 param-baseline` write is in progress.
- No lifecycle command (boot, start, stop, restart, shutdown) is running or
  queued on the system daemon.
- III's flight stack is stopped. A reboot drops PX4's uXRCE-DDS link and
  unregisters III's PX4 modes, so `iii px4 reboot` refuses while III runs.
  Stop it first (`iii system stop`), or pass `--restart-iii`, which stops III,
  reboots, waits for PX4 and then starts III again (`iii system start`, with
  its own checks, including the baseline check). If III cannot be started
  again, the command ends with a partial result and says so.

While the flight controller reboots, the daemon refuses `boot`, `start` and
`restart`. The command then follows the reboot with one line per stage: PX4's
link drops, its heartbeat returns, and its parameters can be read through the
link again. It reports how long each stage took (`--timeout`, default 180 s).
The daemon checks PX4's clock at once afterwards (`real`, `opti_track`) and
the report shows the result.

The open flight's timeline records `px4_reboot`, and then
`px4_reboot_completed` (`seconds`) or `px4_reboot_failed` (`error`), which
explains the gap in the flight's PX4 data. The lost link does not cut the
flight: while the link is down, the flight data cut policy treats the armed
and in-air state as unknown and does nothing, and PX4 comes back disarmed.
When the link returns, the daemon lists PX4's logs again.

The Runtime API and the GUI show the reboot as planned, not as a fault. The
daemon's reboot status is part of the `flight_data` domain (`px4_reboot`).
While it runs, the link's loss and return are info events, the vehicle state
stays unknown (flight commands and runtime mutations stay refused) with a
reason naming the reboot, and the GUI shows a "Flight controller rebooting
(planned)" banner with the stages (requested, link dropped, heartbeat back,
parameters readable, done or failed) and their times; the Flight page keeps
the last reboot. A reboot that fails, or still runs after 180 s (`overdue`),
is an operator warning, and from then on a lost link is a fault again. The GUI
has no reboot button.

`iii px4 param-baseline` through the Pi reboots through the same path, with
the same refusals. When it may not reboot, for example because III is
running, it still writes and checks the parameters, ends with a warning
(exit 10), and names `iii px4 reboot` as the next action (with
`--restart-iii` when III runs). The USB path reboots over USB as before.

## Check at boot and start

On `real` and `opti_track` the Pi compares the flight controller with the
profile's baseline before every system boot and start: from the GUI, from
`iii system boot|start` routed through the Runtime API, and from `iii system
boot|start` on the Pi. A difference, or a flight controller whose parameters
cannot be read, refuses the boot or start with the differing parameters and
the command to run:

```text
PX4 parameters differ from the opti_track baseline: UXRCE_DDS_PRT is 8889
(baseline 8888), ... Run `iii px4 param-baseline --profile opti_track`.
```

Stop and shutdown are never refused. The current comparison is available from
`GET /cli/px4/parameter-baseline` on the Runtime API.

`hil` and `sim` fly a simulated PX4 and are not checked. The OptiTrack
rehearsals run an aircraft profile against a simulated PX4; they set
`III_PX4_SIMULATED=1` for the Runtime API, which skips the check there.
Never set it on an aircraft.
