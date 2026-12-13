# Field Inspection Operations

This document is the authoritative operator workflow for the field inspection
demo on the `real` runtime profile. Simulation staging helpers are development
tools and are not part of this workflow. OptiTrack lab flights use the reduced
`opti_track` profile instead, which has no cable, payload, or perception
workflow; follow the [OptiTrack lab session checklist](opti-track-lab-session-checklist.md)
for them.

## Control Authority

Only one system owns flight setpoints at a time. The GUI reports the fused owner
as PX4 manual/Position/Hold, Mission, CustomOperation, or a control transition.

| Activity | Authority |
| --- | --- |
| Arm, takeoff, manual positioning, manual landing | RC or QGroundControl |
| Inspection, reach cable, charge, leave, resume | onboard Mission executor |
| Typed engineering maneuvers | CustomOperation executor |
| Safety response | PX4 failsafe, RC, or QGroundControl |
| Configuration and mission intent | GUI through `iii-runtime-api` |

The GUI Flight page is for simulation and commissioning. It is not a joystick
and is not the primary field flight-control path.

### Starting a mission from the RC mode switch

A mission runs when PX4 activates the selected mission's owned mode (its first
mode) with the mission's mode executor in charge. The GUI's start requests that
mode. The RC mode switch (channel 6) selects Position, Hold and **Mission**,
and the Mission position starts the selected mission too:

1. The selected mission registers a mode named **III Mission** that replaces
   PX4's internal Mission mode, so the switch's Mission position (and "Mission"
   in QGroundControl's mode menu) activates it whichever external-mode slot it
   has.
2. III Mission holds the position where it was activated for 1 s, then
   requests the mission's owned mode, the same request as the GUI's start.
   PX4 switches and puts the executor in charge; the mission runs as from the
   GUI, and QGroundControl shows the mission's own mode names from then on.
3. If PX4 does not switch, III Mission repeats the request every 0.5 s, six
   times in all, then keeps holding and logs an error. Switch to Position or
   Hold.

The owned mode cannot replace PX4's Mission mode itself: PX4 then records the
request as its internal Mission mode and never puts the executor in charge
([PX4#25707](https://github.com/PX4/PX4-Autopilot/issues/25707)).

- **Select first.** The switch starts whatever mission is selected (GUI
  Mission page, or `iii mission select <catalog_id>` on the stored host,
  `iii host set`, or with `--host <pi>`; the profile default otherwise). The
  selection is stored on the aircraft and survives restarts and power cycles;
  `iii deploy dev`, `iii host provision` and `iii mission select --default`
  reset it. The GUI header shows the selected mission on every page.
- **Only while armed.** III Mission does not act while disarmed (PX4 shows
  the mode Mission, nothing happens), so the switch cannot start a mission
  that arms and takes off from the ground
  (`opti-track-cycle`, `opti-track-mode-loop`, `reach-charge-leave`); start
  those from the GUI. Armed on the ground, the switch starts the mission's
  first mode after the 1 s hold, which for those missions takes off.
- **Ending it.** Position or Hold ends the mission, as before. Mission again
  starts it again, in the air too, after any end (a pilot takeover,
  completion, abort or failure). The mission then starts from the beginning;
  nothing of the earlier run is resumed or adopted
  ([mission layer, section 3.1](mission-and-behavior-layer.md)).
- **The GUI start checks more.** Started from the switch or QGroundControl,
  the mission skips the Runtime API's start checks (mission catalog state,
  clock, operator lease); PX4's arming checks and the mission executor's own
  checks still apply.
- **Fallback.** If the stack stops answering, PX4 falls back to its internal
  Mission mode. Boot and start are refused while PX4 holds a mission plan (for
  example one uploaded from QGroundControl), so that fallback is refused and
  PX4 stays in its current mode.

## Aircraft Prerequisite: Hover Thrust

Before flying cable releases, set PX4's `MPC_THR_HOVER` to the aircraft's
measured hover thrust, for example the `hover_thrust_estimate` of a steady
hover in a flight log. PX4 restores it on every disarm, including on the cable,
so every CableTakeoff starts from it: an untuned value (PX4's default is 0.5)
makes the takeoff from the cable sag by tens of centimetres. The Leave Cable
push sizes itself from the hover thrust measured in flight, but only if the
aircraft flew steadily before landing on the cable. The runtime never writes
PX4 parameters; this is a manual commissioning step. See
[Leaving the cable](mission-and-behavior-layer.md#leaving-the-cable). Measure it
per payload configuration: the OptiTrack lab flies with and without the payload.

## Aircraft Prerequisite: PX4 DDS Domain

`iii host provision` writes the stack's ROS 2 domain for every aircraft profile
(`--ros-domain-id`, default 42) into `/etc/iii/runtime.env`. Set the flight
controller's `UXRCE_DDS_DOM_ID` to the same value (PX4's default is 0) and
reboot it; otherwise no PX4 topic reaches the stack. `iii px4 param-baseline
--profile real --host <pi>` sets it together with the rest of the
[real PX4 baseline](px4-parameter-baselines.md), and the Pi refuses to boot or
start the system while the flight controller differs from that baseline. `iii
px4 inspect --host <pi>` proves the domain with a `/fmu/out/vehicle_status_v1`
sample in it.

## Preparation And Start

1. On the aircraft, provision the real-profile runtime environment
   (`iii host provision --profile real`) and start the independently
   supervised `iii-runtime-api.service`. The runtime API is unauthenticated
   (developer access); the ground-control proxy refuses a runtime whose identity
   or profile does not match the pinned values.
2. On the operator laptop, [install the `deploy` ground-computer profile](ground-computer-installation.md),
   provision `~/.config/iii-ground-control.env`, and run `iii gc start` (the
   GUI is then at `http://127.0.0.1:5173`).
   Confirm the pinned aircraft, runtime, and profile before connecting.
3. From Mission, use **Start aircraft system** for the canonical supervised
   boot/start path and confirm every readiness stage. The flight controller must
   be powered and connected first: the runtime API refuses runtime lifecycle
   commands unless live PX4 state shows the aircraft disarmed and landed.
4. Before arming, confirm the **Onboard clock settled** preflight item. The
   Pi has no trusted real-time clock, so chrony steps the clock when it first
   reaches a time source. A step during flight shifts every ROS timestamp and
   PX4's synchronized time. The item passes only when chrony is synchronized
   (`Leap status: Normal`) with a residual offset within 0.1 s. It is a hard
   gate for inspection activation and Runtime API arming on aircraft profiles.
   The Pi therefore needs a reachable time source in the field. On the Pi,
   `chronyc tracking` shows the same state. When the clock is unsettled, the
   GUI runs `iii host clock sync`, which steps the Pi or, without internet,
   makes the ground computer its time source; see
   [aircraft clock synchronization](ground-computer-installation.md#aircraft-clock-synchronization).
5. Arm and take off with RC/QGroundControl.
6. Fly manually to the powerline overview position.
7. Start PL mapper and inspect the live vector and orthogonal projection views.
8. Store the powerline overview after visual approval. PX4 must report RTK
   fixed (see [Stored overviews](#stored-overviews)).
9. Fly manually to each pylon and capture endpoint 1 and endpoint 2. Capturing a
   slot again replaces it; clear removes both.
10. Position the aircraft outside the corridor, between pylons. Starting from
   either side is supported. The onboard eligibility check is authoritative.
11. Confirm every hard preflight item and start the constant inspection mission.

See [Stored overviews](#stored-overviews) for how the overviews are kept, when
they must be captured again, and what refuses a capture or a start.

## Stored Overviews

The powerline overview and the two pylon endpoints are stored per runtime
profile in WGS84 with AMSL altitude, in memory and in
`$CONFIG_BASE_DIR/overviews/<profile>/powerline_overview.yaml` and
`pylon_overview.yaml` (format v3). On the Pi each profile (`real`, `hil`,
`opti_track`) has its own directory, and no profile reads another's files.

**Re-projection.** Every read (the mission's Get, the GUI status, the
visualization) projects the stored overview into the world frame of the PX4 EKF
origin at that moment (`vehicle_local_position` `ref_lat`/`ref_lon`/`ref_alt`),
with PX4's own azimuthal equidistant projection (Earth radius 6 371 000 m). The
world frame is x north, y west, z = altitude − `ref_alt`. When PX4 moves its
origin while III runs (a flight-controller reboot, a brownout, *Set EKF origin*
in QGroundControl / `SET_GPS_GLOBAL_ORIGIN`), the next read gives the new world
coordinates of the same places. Every read returns the origin it used. Without
a PX4 origin, or with a PX4 sample older than 1 s, nothing is returned; the
overview is reported as stored but not placeable, with the reason.

**Use-time check.** The mission nodes that use the overview coordinates
(PowerlineWaypointProvider, PhaseWaypointProvider and VerifyPowerlineDetected)
compare the origin the overview was read under with PX4's current origin. A
mismatch, an unknown origin or a pylon overview outside frame `world` fails the
node with the reason in the mission log, and the mode ends in Hold.
VerifyPowerlineDetected sits inside retries, so it holds at the sensing position
until they are spent. The inspection start check reports the provider's reason
as well. Restart the mission after an origin change; the next Get re-projects.
A waypoint path that is already flying is not re-checked: PX4 shifts its local
position on an origin change while flying. Stop with Hold or Position if the
origin is changed in flight.

**Capture gate.** A capture (powerline overview or pylon endpoint) needs a
valid PX4 origin and GNSS samples at most 1 s old, with no dead reckoning, and
it records them:

| Profile | Receiver (`vehicle_gps_position`) | Fused estimate (`vehicle_local_position`) |
| --- | --- | --- |
| `real` (and any other aircraft profile) | RTK fixed (`fix_type` 6), eph ≤ 0.10 m, epv ≤ 0.20 m | eph ≤ 1.0 m, epv ≤ 1.5 m |
| `sim`, `hil` (PX4 SITL: always 3D fix, eph 0.9 m) | 3D fix or better, eph ≤ 2 m, epv ≤ 3 m | eph ≤ 2 m, epv ≤ 3 m |

A refusal names what to wait for, for example `RTK not fixed: fix_type 3 (3D
fix), receiver eph 1.20 m, epv 2.10 m; wait for the RTK base survey-in and
corrections in QGroundControl until PX4 reports RTK fixed`. A capture is also
refused when the PX4 origin or a position reset changes during it (the
powerline's stability window, or the pylon's dwell). On `real`, typed pylon
coordinates (`store_pylon_overview`, an engineering and SIM staging path) are
refused.

**The PL mapper.** Storing the powerline overview only stores it: it writes
the WGS84 snapshot of the mapper's current measured lines and nothing else.
The mapper keeps its state (no freeze, no stop, no start; user decision
2026-12-11), so start it before storing (step 7) and stop it from the GUI when
it is no longer needed; a mission without perception stops it when it starts.
The capture takes only measured lines: while the mapper holds its lines
(`held (frozen)` or `held (predicted)` on the Perception page) the Runtime
refuses the capture, and the provider waits for measured samples until its
timeout.

**Too few lines.** The Runtime refuses a powerline capture while the mapper
has fewer than 4 live lines. Every refused powerline capture (this one, a held
estimate, or the provider's own reason) names the mapper's newest lines and
where the aircraft was, on the GUI and in the flight record's Runtime API
journal (`logs/journal/runtime_api.log`, WARNING `command rejected:
powerline.overview.update`). For example: `at least 4 live powerline lines are
required; the PL mapper has 1 live line (measured): id 1 at [-5.71, -1.50, 6.32]
m (drone frame, in view); the vehicle is at [5.21, -4.78, 2.96] m (world),
heading -27 deg, pose 0.1 s old`. The line positions are in the mapper's drone
frame (x forward, z up from the aircraft). Few lines with the aircraft beside
the corridor means it should move under or beside the conductors so that all
of them are in the radar's view. Few lines with the aircraft under the
conductors points at the radar or the mapper.

**What is recorded.** The profile, the UTC capture time, the open flight-data
flight, the source, the PX4 origin at capture, the receiver fix type and
eph/epv, the fused eph/epv and dead-reckoning flag, and the line count.
Each pylon endpoint has its own record. The GUI Perception page shows them,
and so does `iii overview status`.

**Durability.** A capture or clear is written to a temporary file, checked,
fsynced, renamed over the file and the directory fsynced. The previous file is
kept as `<file>.bak`. Memory changes only after the write succeeds, so a failed
write leaves the stored overview unchanged and returns the reason. On load the
file must be intact: its integrity checksum, required keys, line count,
finite and in-range coordinates, and, for pylons, two distinct endpoints 1 to
2000 m apart. A torn, truncated or empty file is replaced by its backup (the
previous capture, reported as `loaded_from_backup` with its own capture time).
Files in the pre-v3 format, at the old shared location
`overviews/powerline_overview.yaml` and `pylon_overview.yaml`, are ignored: they
have no profile, capture time or GNSS quality, and their altitude and projection
do not match PX4's. The provider reports them, and the overviews must be
captured again.

**Clear.** *Clear powerline overview* and *Clear pylon overview* on the
Perception page, or `iii overview clear powerline|pylons|all`, remove the
memory copy, the file and its backup. Both are refused while Mission or a
custom operation owns control.

### Operator procedure (RTK base session)

The RTK base surveys itself in each session, so its position, and every
position the aircraft measures, moves by the survey-in error from session to
session. **An overview is only valid for the base session it was captured
in.**

1. Set up the RTK base and let its survey-in complete; feed the corrections
   through QGroundControl (base station or NTRIP).
2. Wait until PX4 reports RTK fixed (QGroundControl's GPS indicator). Captures
   are refused until then.
3. Capture the power-line overview, then both pylon endpoints, in this session.
   Check on the Perception page (or with `iii overview status`) that each record
   shows the current time, profile `real` and `RTK fixed` with centimetre eph.
4. After any base move or re-survey, and at the start of every session or day,
   capture the power-line overview and both pylons again (or clear them first).
5. Starting a mission that uses overviews older than 12 h needs a confirmation
   in the GUI ("captured in an earlier base session? recapture"). Confirm only if
   the base has not moved or re-surveyed since the capture.

Battery reset is a simulation-only engineering control. It is absent from the
real-profile GUI and runtime command surface; field operation always uses the
aircraft's measured PX4 battery state.

## Configuration Changes

Every configuration change requires the configuration server to be available
(it runs whenever III is booted, also with the stack stopped) and to accept the
typed value. With the stack stopped, a value is saved and each node takes it
when it starts; the GUI's answer says which values were applied live. Changes are rejected while Mission owns control.
Non-constant parameters may be updated while disarmed and landed or while PX4
is in Hold. Constant parameters may be edited only while disarmed and landed;
the GUI marks them **Only valid after system restart** after persistence.

Use **Parameter cold restart** ("Apply pending constants") on the engineering
Runtime page to restart III cold (shutdown and boot, the open flight continues,
then start; also from a stopped stack) and promote accepted constant values:
a constant is read only when a process starts, so a stack stop and start does
not take it. An ordinary full cold restart also consumes the same saved
values.
Neither restart is automatic, and both remain gated by fresh disarmed-and-landed
state.

## Takeover And Restart

For unexpected behavior, select Hold or Position with RC/QGroundControl. PX4
changes mode independently of the browser and deactivates the onboard executor.
The GUI records the takeover and reconciles to the new owner. It never
reactivates autonomy automatically. Inspect the cause, restore an eligible
state, and issue a fresh **Start Inspection** command.

Use RC/QGroundControl in every phase, including inspection, reach, charging,
leave, and recovery. On cable, first understand latch and gripper state before
commanding movement.

## Link And Process Loss

| Loss | Aircraft behavior | GUI behavior |
| --- | --- | --- |
| Browser close or lease expiry | Onboard autonomy continues | Mutations stop; a new lease is required |
| GC proxy or operator network loss | Onboard autonomy continues | State is marked stale; commands are rejected, never queued |
| Runtime API restart | Onboard autonomy continues | Reconnect waits for a complete snapshot before enabling commands |
| PX4 telemetry loss | Existing PX4/onboard behavior continues | Safety-dependent commands fail closed |
| ROS/uXRCE source loss or disagreement | Onboard safety remains authoritative | Affected gates fail closed and both sources remain visible |

Reconnect never replays a command. Every new mutation gets a new request ID and
requires current authoritative state.

## Stop Criteria

Stop mission operation and use RC/QGroundControl when the GUI reports PX4
failsafe, mission error, perception loss, charging failure, control-transition
timeout, stale safety telemetry, or an unexpected setpoint owner. Keep the
aircraft in Hold/Position unless a more urgent PX4/RC action is required.

The persistent alert links to Mission details. Preserve the inspection rosbag
and runtime logs; they include recent command, mode, ownership, and event context.

## Shutdown

After manual landing and disarm, verify fresh landed state, stop the managed
aircraft nodes from Runtime, and retain the runtime API until logs and rosbag are
exported. Stop the operator stack with
`~/.local/share/iii/gc/workspace/scripts/workspace/iii_ground_control.sh stop`;
it captures timestamped Compose
logs. Simulation fixture staging is documented separately in
`src/III-Drone-GC/docs/gui-v2-sim-e2e-smoke.md` and is never a field procedure.
