# Charger/Gripper Safety

After a cable landing the aircraft hangs **disarmed** under the power line,
held only by the magnetic charger/gripper. This document covers how the stack
keeps that hold. It describes where each rule is enforced, why restarting
onboard software on the cable is safe, the GUI's operator override, the
CLI-only bench override, the bench test of the aircraft, and the SIM
qualification.

Profiles: `real`, `sim` and the HIL workstation run the same driver,
`magnetic_charger_gripper` `charger_gripper_node.py`; in `sim`/`hil` it talks
protocol 2.1 to the simulated board (`magnetic_charger_gripper_sim`
`sim_charger_gripper_board`) over a pseudo-terminal. Both live in the public repository
[`magnetic-charger-gripper-ros2`](https://github.com/DIII-SDU-Group/magnetic-charger-gripper-ros2)
(`src/magnetic-charger-gripper-ros2`); section 8 says what lives where and
summarizes the board's serial protocol. `opti_track` runs no charger/gripper.

## 1. Rules

- **R1** The gripper CLOSE (arm) command is sent successfully before every
  cable landing, and that can be verified.
- **R2** No disarm until the gripper reports CLOSED, and only through a
  normal PX4 landing (land detector). An unlatched gripper therefore means the
  aircraft simply descends to the ground.
- **R3** The stack never opens the gripper before the aircraft is in flight
  with upward thrust. Only the operator can: the GUI's Open is an operator
  override (section 4), and so is the CLI's bench override (section 3).
- **R4** Once the gripper has opened and the aircraft is surely in flight, it
  descends slowly.
- **R5** The aircraft is never disarmed with the gripper open: not on the
  cable, not in the air.

The magnetic gripper's CLOSE command *arms* it. The board keeps reporting
OPEN until a conducting cable enters and the gripper latches; then it reports
CLOSED. The board sends its status once per second.

### 1.1 What CLOSED means, and cable latch confirmation

On 2026-12-08 (flight review S1, records `15-23-38Z` and `15-27-18Z`) the
stack took a single CLOSED frame as a latch and commanded PX4 Land "on the
cable"; the gripper had only touched the conductor, and the aircraft came down
to the ground. What the recorded topics show:

- CLOSED is not the commanded state: the stack commanded CLOSE throughout
  while the board reported CLOSED, OPEN, CLOSED, OPEN (15:27:07-10) and
  CLOSED for three frames, then OPEN (15:30:05-08), with no OPEN command.
- It is a sample of the board's own latch sensing, taken once per frame and
  not debounced. It also reads CLOSED while the aircraft falls away under PX4
  Land (15:30:07-08). The user's diagnosis: the board's CLOSED is (derived
  from) the conductor's charging power or current, which starts to rise
  before the gripper is fully latched. The firmware is not in this repository
  or on the field laptop, so this is not confirmed in code; the serial frame
  carries the gripper status as its own byte
  (`status_message_gripper_status_index`), next to the charger status and the
  charging power.
- In every genuine latch (13:18:49 pilot-flown, 15:28:11 by hand) the charger
  reported CHARGING (operating mode 2) from the frame after the first CLOSED,
  its published power (a 3-frame average) rising 15, 31, 47 W to a plateau of
  43-49 W, and CLOSED held until an OPEN command. In both false latches the
  charger stayed DISABLED at 0 W.
- The push was too weak to latch: the line PID's 0.2 m/s velocity setpoint
  against the conductor gave PX4 about 1.07-1.10 x hover thrust (PX4's
  `MPC_Z_VEL_P_ACC` 4 x 0.2 m/s error = 0.8 m/s^2), and the stack stopped
  pushing at the first CLOSED frame.

Firmware v2 derives CLOSED from the sensed current against field-tuned HIGH
and LOW thresholds. The board never reports a false OPEN, but it can report a
false CLOSED (a flicker while the gripper only touches the conductor). A
descending aircraft can never close the gripper: the conductor is caught from
below. The cable landing rework agreed on 2026-12-11 therefore takes the
board's CLOSED as the latch and proves the latch by pushing on and then
checking that the conductor carries the aircraft. The charger's status and
power are no longer latch evidence.

The latch rule is the same in Core (`GripperEvidence`) and in Mission
(`gripper_safety::GripperBoardHistory`, which the trees and the mode
executor's Land gate use):

- **A latch** is the board's CLOSED flag. With
  `cable_latch_use_closed_window` false (the default) the first fresh CLOSED
  frame is a latch. With it true a latch needs `cable_latch_confirm_min_frames`
  (4) consecutive CLOSED frames over `cable_latch_confirm_min_duration_s`
  (2.5 s), never fewer than 2 over 1.5 s, with no OPEN frame and no gap over
  2.5 s between them. Either way, any OPEN frame or a stale status (no fresh
  frame for 2.5 s) after the latch is a **latch loss**. The rule is read when a
  CLOSED run begins, so a run keeps the rule it started with.
- **A release** (for CableTakeoff from the cable and for the node's OPEN gate)
  is two consecutive fresh OPEN frames over a board period. The mission's
  release waits (Leave Cable and after a failed cable landing) count only
  frames received after the OPEN command.
- **A frame says nothing about what happened after it.** The board reports
  about once a second, so a gripper can latch up to a second before the
  board says so (soak-4b S018: latched 0.25 s after contact, reported
  0.85 s after contact). A decision about what the gripper holds *after* an
  event (a failed attempt, contact, an OPEN command) uses only frames
  received after that event: the release decision after a failed landing,
  the release waits and Core's pre-failure CLOSED re-check. A board silent
  for `cable_landing_board_fresh_frame_wait_s` (1.5 s, 1.5 board periods;
  runtime-editable, read at use) after the event is not known OPEN (and not
  known CLOSED).
- **Cable landing** (Core's CableLanding, one bundled maneuver):
  1. *Approach.* The line PID climbs to the conductor, never slower than
     `cable_landing_stall_min_commanded_ascent` (0.05 m/s), also while it
     centres on the conductor. It switches to the push on the first of: any
     fresh CLOSED frame (anywhere, no distance check); the gripper at
     `cable_landing_gripper_capture_z`; or a stall near the conductor (the
     measured climb below `cable_landing_stall_velocity_fraction` (0.5) x the
     commanded one for `cable_landing_stall_hold_s` (0.3 s)).
     Within `cable_landing_safety_zone_radius` of the conductor the approach
     also fails on its motion margins: the velocity across the conductor
     (`cable_landing_safety_margin_max_xy_velocity`, 0.5 m/s), the yaw error
     (`cable_landing_safety_margin_max_yaw_error`) and the yaw rate
     (`cable_landing_safety_margin_max_yaw_rate`). They judge the approach
     only and stop at contact. After contact the aircraft's motion is the
     contact's: the gripper's V centres the conductor, and once the gripper
     has latched the aircraft swings on the conductor under the push. The
     board reports the latch only with its next frame (about 1 Hz), 0.1 s to
     1 s later. In 402 SIM landings the velocity across the conductor stayed
     at or below 0.042 m/s up to the latch, and reached 0.57 m/s between the
     latch and its first CLOSED frame (soak-4b cycle 105, S018: the 0.5 m/s
     margin failed a landing whose gripper had latched 0.36 s before and
     reported CLOSED 0.24 s after). The two windy field approaches of
     2026-12-08 reached 0.18 m/s. From contact on, the V gate (the conductor
     inside the gripper), the rise guard, the push timeout and the CLOSED
     re-check bound the push. Every safety-margin failure line names the
     phase (and the time since contact), the board state, the conductor
     estimate (live or frozen, its age, how far its last update moved it)
     and the reference, so the record alone tells contact motion from an
     estimate jump or a reference kink.
  2. *Push.* An open-loop upward acceleration of
     `cable_push_thrust_over_hover` (1.3) x the hover thrust measured before
     the landing, capped by `cable_push_max_thrust`, ramped by
     `cable_push_jerk`. On a latch it keeps pushing for at least
     `cable_latch_min_push_s` (2 s) from the first CLOSED frame; then the
     latest frame must still be CLOSED. Any OPEN during that time aborts the
     push. The rise guard (`cable_push_rise_guard_contact_allowance_m` 0.15 m,
     `cable_push_rise_guard_max_rise_velocity_m_s` 0.3 m/s held 0.1 s,
     `cable_push_rise_guard_max_rise_m` 0.3 m) only ends the push (ramp down to
     hover); it never fails the landing by itself. A rise-guard trip during the
     minimum push while CLOSED goes straight to the hold check.
  3. *Hold check.* Ramped down to hover, a staged thrust reduction to
     `cable_hold_check_min_thrust_fraction` (0.8) x hover thrust
     (`cable_hold_check_stages` 4 x `cable_hold_check_stage_duration_s` 0.5 s,
     the last held `cable_hold_check_final_hold_s` 1 s). It passes when the
     aircraft sinks no more than `cable_hold_check_max_sink_m` (0.15 m) and no
     faster than `cable_hold_check_max_sink_velocity_m_s` (0.3 m/s, unfiltered,
     for 0.1 s), and the gripper still reports CLOSED. Any OPEN fails it.
     From the confirmed latch on, the push, the hold check and the re-check
     depend only on the board state, PX4's thrust and the vertical motion:
     their setpoints are accelerations, and neither the conductor's
     visibility (it sits in the gripper, out of the sensor's view) nor the
     approach's geometric safety margins can fail the landing then.

  The push's ramps (the push up, its ramp down into the hold check, and its
  ramp down after a failure) never change faster than the mission executor's
  reference continuity envelope admits at its setpoint period: the executor
  reads only every fourth or fifth of Core's references (`/control/dt`,
  0.2 s), so the rate is (half of
  `/mission/reference_continuity_acceleration_tolerance_m_s2` + the envelope's
  jerk bound x `/control/dt`) / (`/control/dt` + 0.1 s), about 1.9 m/s^3 with
  the defaults (2.25 m/s^3 in the real set). `cable_push_jerk` is capped by
  it. A faster ramp (4 m/s^3) tripped the envelope in a fault-free SIM
  landing (W7 6.4, 2026-12-11): the executor saw 0.99 m/s^2 in 0.2 s against
  its 0.95 m/s^2 limit, stopped the reference and the landing aborted with
  the gripper CLOSED.
  4. *Pre-failure re-check.* Before the landing fails (no CLOSED within
     `cable_landing_latch_push_timeout_s` (6 s), a rise-guard stop without a
     latch, an OPEN during the minimum push, PX4 no longer applying the push,
     a failed hold check, or any failure the maneuver's own checks find
     after contact: the V gate, the conductor's position lost, the target
     changed), Core looks at the gripper. If the board has sent no frame
     since contact and its last frame is not a fresh CLOSED, Core first
     ramps the push down to hover and waits up to
     `cable_landing_board_fresh_frame_wait_s` (1.5 s) for the next frame; a
     board still silent then counts as not CLOSED. If
     the gripper reports CLOSED, the landing restarts from the hold check, at
     most `cable_hold_check_max_reentries` (2) times. Otherwise, or once the
     cap is reached, the landing fails. No failure after contact ends the
     landing directly with the push still commanded (that cut the thrust
     from up to 1.3 x hover to the position hold in one step). A gripper no
     longer commanded CLOSE never re-enters the hold check: the push ramps
     down and the landing fails. Only PX4 leaving offboard, disarming or
     landing ends it at once (PX4 then no longer follows Core's reference).
     The failed landing's `[reason_code=...]` is that of the failure that
     started the re-check (`TARGET_INVALID` for a lost or changed target,
     `GRIPPER_NOT_READY` for a gripper no longer commanded CLOSE,
     `MANEUVER_FAILED` for the V gate and the push's own failures); a push
     failure whose re-check found the board silent ends with
     `GRIPPER_NOT_READY` (the gripper's state is unknown).

  The landing **succeeds** when the hold check has passed with the gripper
  still CLOSED. It **fails** when the gripper is not CLOSED at the re-check,
  or the re-entries are used up. A failed landing ramps a push down to hover
  and holds position on the aircraft's own thrust; it never leads to a Land.
  Core accepts a FlyToObject (back to the staging position under the cable)
  right after any failed landing, also while it still places the aircraft on
  a cable (the board CLOSED, or the gripper at a conductor), as long as PX4
  reports the aircraft airborne and commanding thrust; the object hover that
  continues its arrival follows the same rule.
- **Land on the cable** (the mode executor): refused without a latch from the
  board and Core's agreement; while it runs a latch loss switches PX4 to Hold
  and ends the mission.

All these parameters are runtime-editable and the same in the real and sim
tracked sets. Core reads the landing, push, rise-guard, stall and hold-check
parameters at the start of each landing; Core and Mission read the latch rule
when a CLOSED run begins.

R1, R2, R4 and R5 also depend on the mission trees, the executor and Core's
cable maneuvers. This document covers the gripper node, which every command
to the board passes through, and every gate above it.

## 2. The node: the single choke point

The logic lives in the driver's `magnetic_charger_gripper/gripper_safety.py`,
which has no ROS dependency. The node (`magnetic_charger_gripper/node.py`)
wires it to the serial port, to PX4 and to ROS.

- **Nothing is written before the board reports.** After the port opens or
  reopens, no byte is written until a valid status frame arrives. The first
  frame since the node was configured sets the commanded state: CLOSED gives
  close, OPEN gives open. Configure, activate, deactivate, cleanup, shutdown
  and error transitions write nothing. A process restart therefore never
  sends OPEN to a latched gripper. GPIO wiring does not touch the pin until
  the first command.
- **Serial errors keep the node alive.** Every timer and service callback
  catches its errors. On a read or write error the node logs it (throttled),
  closes the port and reopens it every second. Writing resumes only after a
  fresh frame. A port that stays silent for 5 s is reopened the same way. The
  port is opened with HUPCL cleared, so closing it (a node stop or crash)
  leaves DTR asserted, and a board with a DTR auto-reset is not reset when
  the port next opens.
- **The OPEN gate.** OPEN is refused (`GRIPPER_COMMAND_RESPONSE_REFUSED`
  with a `message` that names the failed condition) unless one of these holds
  or the request is the operator's override (below):
  1. the board reports OPEN in two consecutive frames over a board period,
     the last at most 2.5 s old (one OPEN frame is not trusted: the board's
     status flickers). This is a no-op, or it disarms an armed, unlatched
     magnet;
  2. PX4 reports the aircraft in flight with upward thrust, all from fresh
     samples:
     - `/fmu/out/vehicle_status_v1` (at most 2.5 s old) reports armed;
     - `/fmu/out/vehicle_land_detected` (at most 2.5 s old) reports none of
       landed, maybe_landed, ground_contact or freefall;
     - `/fmu/out/vehicle_local_position_setpoint` (at most 1.0 s old)
       commands upward thrust of at least 0.15, and of at least 70 % of PX4's
       own hover thrust. PX4 realizes an upward acceleration a as
       thrust = hover × (1 + a/g), so the hover thrust is
       thrust / (1 + a/g). This is `MPC_THR_HOVER`, or the hover thrust
       estimate when PX4 uses it.

     Unless the board has confirmed OPEN, the request takes a fresh sample
     of each input older than 0.2 s (setpoint) or 1 s (status, land
     detector), in vehicle time, waiting at most 2 s in total, so it never
     judges a sample left over from an earlier decision (a 2026-12-11 SIM
     refusal judged a 119 s old setpoint). A bench OPEN does the same for
     the status and land samples.

     Leave Cable's push followed by `WaitForPX4Airborne` meets this
     condition. The setpoint arrives every PX4 control cycle, so the node
     subscribes to it only while an OPEN is being decided (one sample, at
     most 1 s) or awaits the board's confirmation, and drops it 5 s later;
     that keeps the Pi's CPU free;
  3. the bench override window is open (section 3).

  CLOSE is never refused. If the link is down or no frame has arrived yet,
  both commands answer ERROR with a message and nothing is written. A CLOSE
  in that state is still recorded, and is written after the first frame; an
  OPEN never is.
- **The operator's override.** `GripperCommand.operator_override` is set only
  by the GUI's Open and Close (through the Runtime API, section 4). With it,
  the node skips the OPEN gate (the board's state, PX4's arming, land
  detector and thrust) and writes the OPEN, logs a WARN
  `OPERATOR OVERRIDE: OPEN commanded from the GUI; overrode: ...` naming the
  state it overrode (for example "the board reports the gripper CLOSED
  (latched) and PX4 reports the aircraft disarmed"), and answers SUCCESS with
  the same text as `message`. It still needs the board link (otherwise ERROR,
  and nothing is recorded for later). An overridden OPEN is never withdrawn:
  it stays commanded, and is resent every command period, until a CLOSE from
  the operator or a mission. Mission trees, the MCP and `iii payload gripper`
  never set the flag and meet the gate.
- **An accepted OPEN the board has not confirmed is withdrawn**, unless it is
  the operator's override. While the board still reports CLOSED, the node
  rechecks the gate on every frame and every command period (500 ms). When
  the gate stops holding (for example, PX4 lands or disarms before the
  gripper releases), the command goes back to CLOSE. The board must report
  OPEN within 2.5 s of the command; if it does not, the commanded state says
  so (also for an overridden OPEN, which is not withdrawn).
- **The commanded state** is published on
  `/payload/charger_gripper/gripper_commanded` (`GripperCommandState`,
  reliable and transient_local). It is published on every change and at
  least every 1 s, and holds:
  - `command`: UNKNOWN until the first frame, then OPEN or CLOSE;
  - `last_command_time`;
  - `board_status`: 255 when there is no frame, or the last one is older
    than 2.5 s;
  - `board_frame_age_s`;
  - `last_refusal_reason`: the last refused, withdrawn or unconfirmed OPEN.

  `GripperStatus` stays what the board reports. Command CLOSE with board
  status OPEN means "armed, waiting for the cable".
- The node never commands OPEN on its own initiative. It commands OPEN only
  on the gripper command service under the gate or with the operator's
  override, or on the bench service. A restarted node has forgotten any
  override: it adopts the board's state (a latched gripper gives CLOSE).

In SIM these rules are the same code: the driver runs against the simulated
board, which sends status frames only while the Gazebo latch state is fresh.

**No stray byte or parameter frame can open or close the gripper (protocol
2.1).** Open and close are two-byte commands (`A5 5A`, `C3 3C`); no single
byte is a command. The driver writes the board's three runtime parameters
(section 8) as 7-byte command frames, each command and each frame as one
`write()` through one writer. The pairs are chosen so that no parameter frame
the driver sends, nor any part of one that lost bytes (a lost `0xFB` start
byte made a frame's `0x00` data bytes an OPEN in protocol 2.0), contains
either pair (`PROTOCOL.md`, "Why these pairs"; the firmware and the simulated
board have exhaustive tests of it). The parameters are therefore written in
any gripper state, also while perched: after a power cycle on the cable the
driver puts its values back in force at once (`link_status`
`PARAMETERS_DEFERRED` now only means the link is not up). Open and close
never wait for a parameter write. A board that speaks another protocol version
is never written to: gripper commands answer ERROR and name the version
mismatch; a firmware 2.0 board (version byte `0x02`, single-byte commands) is
reported with "flash firmware 2.1".

## 3. Bench override (CLI only)

On the bench in the lab the aircraft is disarmed on a stand and a test
conductor is latched under a test conductor's supervision. The gate above
refuses OPEN there (the board reports CLOSED, PX4 reports disarmed). The
override:

```bash
iii payload gripper open --bench --host <pi>
```

- CLI only. The command is routed to the Pi with an interactive SSH terminal
  (`ssh -tt`). It is refused before routing, and again on the Pi, with
  `--json`, `--non-interactive`, `--confirm`/`--yes`, a stdin that is not a
  terminal, or when an agent tool runs it (`III_AGENT_TOOL`; the MCP sets
  this for every CLI child). The GUI, MCP and Runtime API have no path to
  the bench service (the GUI's Open is the operator override of section 4,
  without these checks). There is no `--dry-run`.
- Checks run on the Pi before the prompt and again after it. Each refuses
  with its reason:
  - PX4 reports disarmed and landed (`GET /cli/vehicle/status`, fresh and
    agreed);
  - Core's awareness is fresh and reports the aircraft on the ground;
  - `/mission/status` shows no active mission and no `reach_cable`,
    `cable_charging` or `leave_cable` active or running;
  - the open flight (`GET /cli/flight-data/status`) has no cut hold, mission
    or custom operation, and is not armed or in air;
  - the timelines of the open flight and up to 49 flights before it show no
    cable landing since the last ground disarm. A cable landing is a
    `gripper_closed` while armed or in air. A ground disarm is a `disarmed`
    while the gripper is known not latched. A history that is unknown or
    cannot be read refuses.
- The command prints a `BENCH OVERRIDE` banner that names the risk (if the
  aircraft hangs on a cable, it falls). The operator types the exact phrase
  `BENCH OPEN: the aircraft is disarmed on the ground`
  (`GripperBenchOpen.CONFIRMATION`). The command then calls
  `/payload/charger_gripper/bench_open` once.
- The node applies its own refusals as well:
  - PX4 does not report the aircraft disarmed and landed (fresh samples);
  - Core reports the aircraft on the cable, or its awareness is missing or
    older than 2.5 s (III's bench interlock, below);
  - a cable mission mode is active, or the mission status is unknown (III's
    bench interlock);
  - the node saw the gripper latch while PX4 reported the aircraft armed (a
    cable landing) and has not seen a ground disarm with the gripper OPEN
    since. During a cable landing (a cable mission mode active, or Core's
    fresh awareness on the cable, the interlock's `expected_latch`) the node
    logs that latch as INFO; a latch while armed with no cable landing in
    progress is a WARN.

  It logs the request and the OPEN at ERROR level with `BENCH OVERRIDE` and
  the requesting user and host.
- Single use: each run opens once. The node writes OPEN for at most 3 s while
  the board still reports CLOSED. If the board has not reported OPEN by then,
  the node commands CLOSE again.

`iii payload gripper close` sends CLOSE, which is always allowed. A plain
`iii payload gripper open` goes through the node's gate and prints its
reason.

## 4. Gates above the node, the GUI's override and restarts

- **Runtime API** (`payload.gripper.open`/`close`, with
  `GripperCommandParameters` from `iii_drone_contracts`):
  - without `operator_override`: refused (`forbidden`) in Mission mode and
    during a custom operation action, and OPEN refused unless the board
    reports OPEN in a fresh frame or the fused PX4 state is armed and in air.
    Example message: "Open refused: the gripper reports CLOSED and the
    aircraft is not armed in flight …". CLOSE is never pre-gated;
  - with `operator_override` (the GC frontend's Open and Close only): sent to
    the node whatever the mission, custom operation, PX4 or board state, with
    the service's `operator_override` set. Only a profile without payload
    refuses it. The event log records the accepted decision with what it
    overrode, and the node's message is the response's `message`.
    `/cli/commands` refuses `operator_override` (`forbidden`): it is the
    GUI's alone;
  - the node's responses map as follows, each carrying the node's message:
    REFUSED to `forbidden`, ERROR and TIMEOUT to `handler_unavailable`,
    INVALID to `invalid_request`;
  - in the payload state, a board frame older than 2.5 s shows the gripper
    as `unknown` and makes the domain stale. The state adds
    `gripper_state`/`gripper_state_label` (Open, Armed (waiting for cable),
    Closed (latched), Opening, Unknown), the commanded state and its age, the
    last refusal and `cable_hold_reason` (below).
- **GUI**: Open and Close are always enabled and always sent with the
  operator override, whatever PX4's armed, landed or thrust state, the
  board's reported state, the cable hold or the mission state, also while an
  earlier gripper command still answers. They are disabled only on a profile
  without payload or while the GUI cannot reach the Runtime API. There is no
  confirmation dialog: an Open on a latched gripper of a perched aircraft
  drops it. The page shows the state, the board status age, the commanded
  state, the last refusal and the cable hold, and the toast shows the node's
  message (which names what an override overrode). The dashboard card, the
  Mission page and the status bar show the same state.
- **MCP**:
  - `payload.gripper` goes through the node's gate (it never sets
    `operator_override`) and returns the response name, the node's message
    and the commanded state.
  - The runtime profile comes from the Runtime API's `/identity`,
    cross-checked with `III_SYSTEM_PROFILE`; an unreadable identity counts as
    a real aircraft. Unless that check proves `sim` or `hil`, the MCP
    refuses:
    - `mission.executor_action` with `force_disarm`;
    - `px4 disarm_direct` with `force`;
    - `px4 arm_direct` with `force`;
    - `px4 set_param` (on a real aircraft, PX4 parameters change only through
      `iii px4 param-baseline`).
  - Also outside `sim`/`hil`, plain `px4 disarm` and `disarm_direct` are
    refused while Core reports the aircraft on the cable without a latched
    gripper, reports its location unknown, or is not received.
  - `mission.set_bool_service` refuses `/payload/charger_gripper/*`.
- **CLI**: `iii payload gripper open|close` go through the node's gate (no
  override); section 3 has the bench override.
- **Legacy tkinter GUI**: Open has been removed, and a refused command shows
  the node's reason.
- **The cable hold (read-only).** The Runtime API's payload state names the
  evidence that the aircraft may hang on the cable
  (`latest.cable_hold_reason`, `iii_drone_runtime/api/cable_hold.py`): the
  gripper reports CLOSED in a frame at most 2.5 s old, Core reports the
  aircraft on the cable, or a cable mission mode runs its tree. The GUI's
  Payload page and dashboard card show it ("the aircraft may hang on the
  cable: …"). It refuses nothing.
- **Restarts and reboots on the cable are allowed.** If the gripper node
  needs restarting while the aircraft hangs on the cable, the aircraft must
  not be left without gripper control, so nothing refuses a restart because
  of the cable: the system daemon's and the Runtime's stop, restart (warm,
  cold, selected nodes), shutdown and service start/stop/restart, the
  parameter cold restart, constant configuration writes, `POST
  /runtime/daemon/restart`, `iii system daemon stop|restart`, `iii api
  stop|restart`, `iii px4 reboot` and the parameter baseline apply keep only
  the rules they had before. `iii deploy dev`, `iii deploy missions` and `iii
  host provision` are refused unless PX4 reports the aircraft disarmed and
  landed (a perched aircraft is) and the session to the Pi runs over
  Ethernet, with `--force` only when the session is not Ethernet or that
  state cannot be read
  ([vehicle gate](host-provisioning.md#vehicle-gate)). A restart is safe because:
  - the charger/gripper node writes nothing before the board's first frame,
    adopts the board's state (a latched gripper gives CLOSE) and never sends
    OPEN by itself; configure, activate, deactivate, cleanup, shutdown and a
    crash write nothing, and closing the port keeps DTR (section 2);
  - nothing else commands the gripper, arms, disarms or moves the aircraft
    on start-up: Core's maneuver controller starts with an empty queue and
    only answers requests; the mission executor registers its PX4 modes and
    the RC switch's Mission position (which PX4 never activates on a
    disarmed aircraft) and runs a tree, arms or commands the gripper only
    after the operator selects a mission; the system daemon and the Runtime
    API only start processes and read PX4 state.

## 5. Bench test of the aircraft

- Purpose: verify on the real board, before the first cable landing, that
  nothing in the stack releases a latched gripper by itself (also through
  restarts), and that the GUI's Open releases it when the operator decides.
- Profile: `real`.
- Authority: test conductor and operator.
- Physical safety state, for the whole test:
  - props **off**;
  - aircraft **disarmed** on a stand;
  - flight controller powered;
  - a test conductor (a piece of conducting cable) held by hand at the
    gripper, so a release only drops the conductor.
- Prerequisites:
  - The Pi runs this change: `iii deploy dev --build`, with the aircraft
    disarmed and landed.
  - The laptop CLI is reinstalled (`install_gc.py`).
  - `iii system status` shows `real`, booted and started, with payload
    active.

Preflight (read-only):

```bash
iii system status
iii payload gripper --help
```

Open the GUI's Payload page. It shows the gripper state, the board status age
(about 1 s or less), the commanded state and the cable hold.

Steps; record each result:

1. **Arm and latch.** Click Close in the GUI. The page shows Armed (waiting
   for cable) and the commanded state close. Move the test conductor into the
   gripper. Within about 2 s the page shows Closed (latched), and the cable
   hold row reads "the aircraft may hang on the cable: the gripper reports
   CLOSED (latched)".
2. **Gated Open refused while latched.** `iii payload gripper open`: refused
   with the node's reason (the board reports CLOSED, PX4 reports the aircraft
   disarmed). The conductor stays held.
3. **Restarts while latched.** Each of these runs (no refusal) and the
   conductor stays held; after each, the node log shows
   `adopted the board's state as the commanded state: close` and no OPEN:
   - `iii system restart --select-nodes charger_gripper`;
   - `iii system restart`;
   - `iii system stop`, then `iii system start`;
   - `iii px4 reboot --restart-iii` (no mission active).
4. **Node crash and respawn while latched.** On the Pi, kill the node:
   `pkill -KILL -f charger_gripper_node.py`. Supervision respawns it within a
   few seconds. The conductor stays held. The node log shows
   `adopted the board's state as the commanded state: close` and no OPEN.
   Repeat with `pkill -TERM`.
5. **No commands for 60 s while latched (board watchdog).** On the Pi,
   freeze the node: `pkill -STOP -f charger_gripper_node.py`. Wait 60 s,
   then resume it: `pkill -CONT -f charger_gripper_node.py`. The conductor
   stays held. **Stop the test** if the board releases: then the board opens
   when commands stop, which software cannot make safe, and the board
   firmware must be checked before any cable landing.
6. **USB unplug and replug while latched.** Unplug the charger/gripper's USB
   cable for about 10 s, then plug it back in. The conductor stays held. The
   node logs the link loss, reopens the port and writes nothing before the
   first frame. The page shows Unknown while unplugged, then Closed (latched)
   again.
7. **GUI Open (operator override).** With the conductor latched, click Open
   in the GUI (no confirmation). The conductor is released. The toast shows
   "OPEN sent as an operator override (GUI); overrode: the board reports the
   gripper CLOSED (latched) and PX4 reports the aircraft disarmed", the node
   log has the same `OPERATOR OVERRIDE` WARN, and within about 2.5 s the
   page shows Open. The commanded state stays open (nothing withdraws it).
8. **Close, latch, bench override.** Click Close in the GUI: Armed (waiting
   for cable). Latch the conductor again (Closed). Run
   `iii payload gripper open --bench` and read the banner. Type something
   other than the phrase: nothing happens. Run it again and type the phrase:
   the conductor is released and within about 2.5 s the page shows Open. Run
   it a third time: it opens nothing new (the board reports OPEN), and is
   refused if any check fails.
9. **CPU.** On the Pi, check with `top` that `charger_gripper_node.py` stays
   about as busy as before this change; it is busier only for a few seconds
   around a gated OPEN.

Pass: no unintended release in steps 1–6, every gated refusal names its
reason, the GUI's Open releases at once with the override WARN, and the bench
override opens exactly once per confirmation.

Stop at once and do not fly a cable landing if the conductor is released in
steps 1–6, or if the board's status disagrees with where the conductor
really is.

### 5.1 Bench test: what CLOSED means (before any P3 cable landing)

- Purpose: establish on the real board what its CLOSED means (section 1.1,
  to-do C6), and set the board's CLOSED thresholds and the latch rule from it.
- Profile: `real`. Authority: test conductor and operator.
- Physical safety state: props **off**, aircraft **disarmed** on a stand,
  flight controller powered, a test conductor carrying current through the
  gripper's charger (the same rig as the field line).
- Hardware change first (the user, outside the software): **reduce the
  conductor current** as decided after 2026-12-08, so that the charging power
  no longer rises before the gripper is fully latched. Record the current
  used.
- Prerequisites: the Pi runs this change (`iii deploy dev --build`, aircraft
  disarmed and landed, Ethernet); `iii system status` shows `real`, started,
  payload active. A flight record is open (`iii flight-data status`), so the
  board's topics are recorded.

Record for every step the frame times of `/payload/charger_gripper/gripper_status`,
`charger_status`, `charging_power` and Core's
`/control/maneuver_controller/combined_drone_awareness` `gripper_latched`
(GUI Payload page or `ros2 topic echo` on the Pi).

1. **Armed, nothing in the jaws.** GUI Close. Expect OPEN, charger DISABLED,
   0 W, `gripper_latched` false, for 30 s.
2. **Jaws closed on air.** Close the jaws by hand (or trip the trigger)
   without a conductor. Record what the board reports. Expect OPEN (no
   current flows without a conductor). If the board reports CLOSED: retune
   the thresholds below before going on.
3. **Touch without capture.** Touch the trigger with the conductor for about
   1 s without seating it, withdraw, repeat 5 times. Expect at most transient
   CLOSED frames; record the longest CLOSED run.
4. **Partial insertion.** Hold the conductor half seated for 10 s. Record
   CLOSED and the charging power. Record the longest CLOSED run (this is the
   case the reduced current must prevent).
5. **Full capture.** Seat the conductor until the gripper latches. Expect
   CLOSED in every frame from the first and `gripper_latched` true from the
   first CLOSED frame (with the window: after the window). Note the charging
   power at the reduced current (for charging, not for the latch).
6. **Retention.** With the conductor latched, pull the aircraft down with a
   spring scale to its flight weight (about 3.5 kg): the gripper must retain
   the conductor, CLOSED and `gripper_latched` stay true. Then pull to 1.5 x
   the weight. If it lets go below the weight: stop, no P3.
7. **Seating force.** Measure with the spring scale the upward force needed
   to seat the conductor from step 3's touch to a latch. The latch push
   applies `cable_push_thrust_over_hover` (1.3) x hover thrust, about 0.3 x
   the weight (about 10 N). If more is needed, raise
   `cable_push_thrust_over_hover` (at most `cable_push_max_thrust` / hover
   thrust) before P3.
8. **Release.** GUI Open: expect OPEN within about 1 s, then a second OPEN
   frame; `gripper_latched` false from the first OPEN frame.

Thresholds: tune the board's CLOSED HIGH and LOW current thresholds (firmware
v2 board parameters) until step 1 never reports CLOSED, step 5 reports CLOSED
in every frame from the first, and step 8 reports OPEN within one frame of
the Open. With the default rule (`cable_latch_use_closed_window` false)
`gripper_latched` follows the first CLOSED frame, so steps 2-4 may show it
true for as long as the board reports CLOSED: the cable landing's minimum
push (`cable_latch_min_push_s`) and hold check reject a touch without a
latch. Record how many consecutive CLOSED frames steps 3 and 4 produce. If a
touch gives a CLOSED run longer than `cable_latch_min_push_s`, set
`cable_latch_use_closed_window` true with `cable_latch_confirm_min_frames` /
`cable_latch_confirm_min_duration_s` above that run, or raise
`cable_latch_min_push_s`. Pass: step 1 never CLOSED, steps 5-6 latched and
retained, step 8 released. Stop and do not fly P3 if step 1 shows CLOSED, a
touch (steps 3-4) holds CLOSED longer than the minimum push without the
window enabled, or step 6 lets go.

## 6. SIM qualification prompt (workstation)

Never run SIM on the field laptop. Hand this to the workstation:

> On the workstation, build the current `deployment-infrastructure-redesign`
> superproject (submodules per `deps/submodule-lock.txt`, a full colcon build:
> `GripperCommand` gained `operator_override`) and boot SIM (`sim` profile;
> the simulated charger/gripper keeps its 1 Hz status default). Open the GUI
> on the Payload page. Abort on the first unexpected error. Record each run
> with its time and result in `docs/sim-qualification-<date>.md`.
>
> 1. **Gated release with a node restart.** Run
>    `reach-charge-leave-experimental`. While perched in Cable Charging:
>    - kill the charger/gripper node's process
>      (`pkill -KILL -f charger_gripper_node.py`) and let Supervision respawn
>      it, then run `iii system restart --select-nodes charger_gripper`. After
>      each, expect: the vehicle stays latched; the node log shows
>      `adopted the board's state as the commanded state: close (board
>      reports CLOSED)` and no `OPEN sent`; charging continues;
>      `/payload/charger_gripper/gripper_commanded` shows command 2 (CLOSE)
>      and board_status 1; neither command is refused;
>    - MCP `payload.gripper open`: REFUSED, with the node's message (the
>      board reports CLOSED, PX4 reports the aircraft disarmed);
>    - `iii payload gripper open`: refused with the same reason;
>    - the vehicle stays latched.
>
>    Then Leave Cable. Expect, in order: the push and `WaitForPX4Airborne`;
>    the gripper OPEN accepted with PX4 airborne (the node log shows
>    `OPEN sent`, with no `refused`, `withdrawn` or `OPERATOR OVERRIDE`);
>    `gripper_commanded` goes from CLOSE to OPEN and board_status reaches 0
>    within 2.5 s; the release, then a slow descent. A
>    `ControlModeConfigGuard: PX4 runs Leave Cable ... without the control
>    mode` WARN means PX4 lost the mode's registered control mode (without its
>    offboard flag PX4 never takes off from the cable, soak-5 S014): its INFO
>    restore must follow before the arm, and the push must then succeed
>    ([Mission and behavior layer](mission-and-behavior-layer.md), section 7).
> 2. **Restarts, a PX4 reboot and the GUI's Open while perched.** Run
>    `reach-charge-leave-experimental` again. While perched and disarmed in
>    Cable Charging:
>    - `iii system restart`: accepted (no `III_CABLE_HOLD`). III restarts,
>      which ends the mission (its PX4 modes go away with the executor).
>      Expect: the vehicle stays latched and disarmed and does not move;
>      PX4 is not armed by anything; the node adopts CLOSE as in run 1 and
>      sends no OPEN; the GUI's Payload page shows Closed (latched) and the
>      cable hold row "the aircraft may hang on the cable: the gripper
>      reports CLOSED (latched); …";
>    - `iii px4 reboot --dry-run`: the refusals named are only the rules from
>      before the cable hold (III running, a mission still active), never
>      the cable; then `iii px4 reboot --restart-iii`: III stops, the reboot
>      is sent (SITL refuses every PX4 reboot: record SITL's refusal as that
>      known limit, see `sim-qualification-2026-12-03.md`), and III starts
>      again. Expect the same as after `iii system restart`;
>    - MCP `payload.gripper open` and `iii payload gripper open`: both
>      REFUSED with the node's reason; the vehicle stays latched;
>    - as the last step of the run, click Open in the GUI: accepted with no
>      confirmation; the toast and the node log show
>      `OPERATOR OVERRIDE: OPEN commanded from the GUI; overrode: the board
>      reports the gripper CLOSED (latched) and PX4 reports the aircraft
>      disarmed`; the latch releases and the disarmed vehicle drops (expected
>      in SIM); `gripper_commanded` stays OPEN with no `withdrawn` line;
>      the Runtime's event log has the accepted `payload.gripper.open` with
>      `operator override (GUI)`. Reset the SIM afterwards.
> 3. **False cable latches** (flight review 2026-12-08, S1). Run
>    `reach-charge-leave-experimental` four times, each with the simulated
>    board's fault set before the cable landing (inside the devcontainer, on
>    the SIM's ROS domain):
>    `ros2 param set /payload/charger_gripper/sim_board fault_false_latch <value>`,
>    and `""` afterwards.
>    - `flicker:1010` (the 15:23 sequence) and `flicker:1110` (the 15:27
>      sequence): at the first Gazebo latch the latch is dropped and the
>      board reports the pattern, then OPEN. Every new CLOSE re-arms the
>      fault, so every attempt fails the same way. Expect, per attempt (the
>      cable landing rework 2026-12-11): the first CLOSED frame starts the
>      push and is the latch (no window); the OPEN frame (within the minimum
>      push for 1010, in the hold check for 1110) fails the attempt after
>      Core's pre-failure CLOSED re-check, and Core holds position; the
>      release decision waits for the board's next frame (the OPEN frame
>      that failed the attempt is from before it ended) and logs `the board
>      reports OPEN in a frame received ... after the failed attempt ended`
>      (or, should PX4's own-thrust hover be confirmed first, `hovering on
>      its own thrust`), and the
>      gripper is opened (`OPEN sent` in the node log; a first refusal by
>      the OPEN gate is retried), the board confirms the release
>      (`the board confirms the release`); the next attempt
>      flies back to the staging position (FlyToObject, no CableTakeoff),
>      closes the gripper and lands again. After the third attempt
>      (`cable landing attempt 3 of at most 3`): the release decision, the
>      flight back to the staging position, `handing over to the operator in
>      Hold` and the mode fails into Hold there. No PX4 Land (nav_state 18)
>      anywhere, no disarm.
>    - `held`: the latch is dropped but the board reports CLOSED until an
>      OPEN. Expect per attempt: the push, `latch confirmed`, the cable hold
>      check failing on the sink (`cable hold check failed`), the re-entries
>      of the hold check while CLOSED (at most
>      `cable_hold_check_max_reentries`), the attempt fails and Core holds
>      position; the release decision waits for PX4 to confirm own-thrust
>      hover (`hovering on its own thrust`, within
>      `cable_landing_release_confirm_timeout_s`, 5 s), the gripper is opened
>      (which ends the fault) and the board confirms the release, then the
>      same retries and the hand-over at the staging position as above. No
>      PX4 Land.
>    - No fault (normal latch): `latch confirmed` at the first CLOSED, at
>      least `cable_latch_min_push_s` (2 s) of push, the hold check passes
>      (`succeeded`), then straight to PX4 Land on the cable (no
>      `HoverOnCable`, no waits), PX4's own disarm (the mission sends none),
>      the latched check and Cable Charging; one attempt.
>    - During one normal run, after the executor logs `Landing on the cable`
>      and before PX4 reports landed, click the GUI's Open (operator
>      override) while PX4 Land runs: expect `LATCH LOST during the landing on the
>      cable`, PX4 Hold (nav_state 4) within 0.2 s, Mission Exit `cable latch
>      lost during the landing on the cable`, and no further descent to the
>      ground. Reset the SIM afterwards.
> 4. **Regression**, at the 1 Hz gripper status:
>    `reach-charge-leave-experimental` twice in a row, then
>    `inspection-production` for one full cycle (land, charge, leave,
>    resume). Report the CLOSED, on-cable, disarm, push and release timings
>    as in `sim-qualification-2026-12-03.md`. Also report every
>    `OPEN refused`, `OPEN withdrawn`, `not confirmed` and
>    `OPERATOR OVERRIDE` line in the charger/gripper log (none are expected
>    in normal runs).

## 7. Known limits

- The board's own behaviour is not verified yet: whether it opens without
  commands (a watchdog), whether a reset releases the gripper, and whether it
  reports CLOSED for jaws closed on air. Bench steps 5 and 6 cover the first
  two. The node cannot make a board that releases on its own safe.
- After a node restart with the board reporting OPEN, the commanded state is
  OPEN, so an armed but unlatched magnet is disarmed. The trees must re-send
  CLOSE before CableLanding and check `gripper_commanded` (R1).
- The PX4 thrust check needs `vehicle_local_position_setpoint`. PX4 publishes
  it only in modes where its position controller runs (Position, Hold,
  Mission, offboard and III's external modes). In Stabilized or Acro, a gated
  OPEN is refused while the board reports CLOSED (the GUI's Open is not).
- Clocks (SIM): the driver measures PX4 sample ages on its ROS clock under
  `use_sim_time` (simulation time) and its board link on the steady clock;
  the latch evidence (Core, Mission) and the trees' timeouts run on simulation
  time (`docs/runtime-launch-and-node-graph.md` section 2.2). A simulation at
  0.3 x real time therefore needs about three times as many board frames for
  the latch confirmation (the simulated board sends at its real-time rate).
- The GUI's Open drops a perched aircraft: nothing in the stack asks for a
  confirmation or checks the aircraft's state first. Only the operator's
  judgement and the Payload page's state (Closed (latched), the cable hold)
  stand between a click and a release.

## 8. Code, interfaces and the board protocol

The driver, its interfaces and the simulated board are the public repository
`magnetic-charger-gripper-ros2` (submodule `src/magnetic-charger-gripper-ros2`,
MIT). It contains nothing III-specific; III plugs into it:

| Package | What | III's use |
|---------|------|-----------|
| `magnetic_charger_gripper_interfaces` | `GripperStatus`, `ChargerStatus`, `ChargerOperatingMode`, `GripperCommandState`, `BoardStatus`, `BoardLinkStatus`, `GripperCommand`, `GripperBenchOpen` | every consumer (Core, Mission, Runtime, GC, CLI, MCP, Supervision's flight data and visualization) |
| `magnetic_charger_gripper` | the driver (`charger_gripper_node.py`), `protocol.py` (v2 framing and link counters), `board_parameters.py`, `gripper_safety.py`, `bench_interlock.py`, `testing.FakeBoard` | the `charger_gripper` entity in `real` and `sim`, and the HIL workstation |
| `magnetic_charger_gripper_sim` | the simulated board (`sim_charger_gripper_board`, protocol 2.1 on a pseudo-terminal), `board_protocol.hpp`, `false_latch_fault.hpp` (`fault_false_latch`) | the `charger_gripper_board` boot service in `sim`, and the HIL workstation |

What stays in III:

- **The bench interlock.** The driver's bench override asks a class named by
  its `bench_interlock` parameter. III's (Supervision passes it, in `real` and
  `sim`): Core's `iii_drone_core.payload.bench_interlock:IIIBenchInterlock`
  (Core's awareness, the mission status; section 3). An interlock that cannot
  be loaded fails the configure transition, so the entity is degraded rather
  than running without it.
- **The parameters.** The driver declares plain ROS parameters with the
  absolute names `/payload/charger_gripper/*`; they are in III's schema, the
  profile's parameter file sets them at launch and the configuration server
  serves the node by name (`parameter_nodes`, in `real` and `sim`). The driver
  does not use III's Configurator, so it neither announces itself (the
  server's 10 s graph scan finds it) nor offers `~/parameter_read_report`.
  The transport and filter parameters are boot-only: `status_feedback`,
  `command_interface`, `serial_port` (real `/dev/iii/charger-gripper`, the
  udev rule in `deployment/hardware/90-iii-hardware-roles.rules`; sim
  `/tmp/magnetic_charger_gripper_sim/board`, the simulated board's link),
  `serial_baudrate`, `serial_timeout`, `gpio_pin`,
  `gripper_open_command`/`gripper_close_command` (the GPIO levels; the serial
  interface writes the protocol's two-byte commands),
  `gripper_command_serial_period_ms`, `status_timer_period_ms`,
  `battery_voltage_average_frames` and `charging_power_average_frames` (real
  5 and 3; sim 1 and 1, every frame as the simulated board sent it before).
  The three board parameters are runtime-editable (below). Protocol v2
  retired the ten `status_message_*` framing parameters, and renamed
  `gripper_command_only` (now `status_feedback`, inverted),
  `gripper_command_interface`, `charger_gripper_serial_port`,
  `charger_gripper_serial_baudrate`, `charger_gripper_serial_timeout`,
  `charger_gripper_rpi_gpio_pin` and the `*_avg_filter_size` pair: a living
  set keeps the retired values in a reconciliation shadow and takes the
  renamed parameters from the tracked default (which is how the sim sets get
  the simulated board's values without an `iii config sync`).
- **The board parameters** (`board_threshold_high_mode3_mode1`,
  `board_threshold_low_mode3_mode1`, `board_charger_power_threshold`), the
  firmware's ids 1-3 with its defaults and ranges; the schema bounds also
  hold LOW <= HIGH (`max(1948, LOW)` and `min(2148, HIGH)`), so the
  configuration server refuses an invalid change, and the driver refuses it
  again. The driver writes them to the board at start, after a board restart
  (frame counter restart) or "defaults in effect", and on every change, each
  frame checked by its ack, retried, and in an order that keeps LOW <= HIGH;
  `link_status` and `/diagnostics` show the desired and in-force values and a
  degraded state with the reason when a write fails.
- **The latch confirmation** (section 1.1: Core's `GripperEvidence`, Mission's
  `gripper_safety::GripperBoardHistory`, `VerifyGripperClosed`), the Runtime
  API's gates and cable hold, the GUI, the MCP and the CLI.
- **The Gazebo latch** (`III-Drone-Simulation` `sim_charger_gripper_plugin.cpp`,
  `charger_gripper_jaws.hpp`): the jaws of III's airframe model on III's
  conductor assets. The simulated board drives it over gz-transport
  (`/sim/charger_gripper/command`: `armed`, `open`; `/sim/charger_gripper/state`:
  `armed=..;triggered=..;latched=..;conductor=..`).

The topic and service names (`/payload/charger_gripper/...`), the node name,
the QoS and the behaviour are unchanged. The interface types are renamed from
`iii_drone_interfaces/...` to `magnetic_charger_gripper_interfaces/...` with
identical fields and constants, so recordings made before 2026-12-10 (which
name the old types) deserialize with the new types; `ros2 bag play` of such a
recording skips the charger/gripper topics with a warning (the old type names
no longer exist).

**The board's serial protocol 2.1** (the repository's `PROTOCOL.md`; board
firmware 2.1; the driver speaks no other version): 115200 8N1. About once per
second a 15-byte status frame: `0xFA`, version `0x21`, frame counter (0 at power-on), battery voltage
(uint16 big-endian, V x 100), charging power (uint16 big-endian, W x 10,
instantaneous), charger status (0 disabled, 1 charging, 2 fully charged),
operating mode (1 mode 1, 2 mode 2 charging, 3 mode 3 harvesting, 4 mode 2 to
mode 3, 5-7 open-core from mode 1-3, 8 open-core done), gripper status (0
open, 1 closed), sensed core current (uint16, raw ADC), flags (bit 0 P&O phase
high, bit 1 defaults in effect), XOR checksum, `0xFC`. Commands: the two-byte
commands `A5 5A` open in any mode and `C3 3C` closes (arms), accepted in modes
5-8 (the second byte within 100 ms of the first; no single byte is a command);
and 7-byte parameter frames (`0xFB`, op set/get, id, int16 value,
XOR, `0xFD`), each answered by an 8-byte ack (`0xF8`, op, id, the value in
force, status, XOR, `0xFC`; also unsolicited "malformed" acks about 100 ms
after a partial frame). The driver drops and counts frames with a bad
checksum, end byte or version, truncated frames and counter gaps
(`link_status`, `board_status`, `/diagnostics`; all recorded in the flight
bags, which record every topic in `real` and `sim`). The battery voltage and
charging power averages are the driver's. The board derives its closed flag
from sensed current, not from a mechanical latch sensor: consumers must
debounce and verify it (section 1.1).
