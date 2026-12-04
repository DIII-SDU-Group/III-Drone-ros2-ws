# Charger/Gripper Safety

After a cable landing the aircraft hangs **disarmed** under the power line,
held only by the magnetic charger/gripper. This document covers how the stack
keeps that hold. It describes where each rule is enforced, the CLI-only bench
override, the bench test of the aircraft, and the SIM qualification.

Profiles: `real` and `opti_track` (the Python node
`III-Drone-Core/scripts/payload/charger_gripper_node`), and `sim`/`hil` (the
simulated node `III-Drone-Simulation/src/sim_charger_gripper_node.cpp`,
which follows the same rules).

## 1. Rules

- **R1** The gripper CLOSE (arm) command is sent successfully before every
  cable landing, and that can be verified.
- **R2** No disarm until the gripper reports CLOSED, and only through a
  normal PX4 landing (land detector). An unlatched gripper therefore means the
  aircraft simply descends to the ground.
- **R3** The gripper is never opened before the aircraft is in flight with
  upward thrust.
- **R4** Once the gripper has opened and the aircraft is surely in flight, it
  descends slowly.
- **R5** The aircraft is never disarmed with the gripper open: not on the
  cable, not in the air.

The magnetic gripper's CLOSE command *arms* it. The board keeps reporting
OPEN until a conducting cable enters and the gripper latches; then it reports
CLOSED. The board sends its status once per second.

R1, R2, R4 and R5 also depend on the mission trees, the executor and Core's
cable maneuvers. This document covers the gripper node, which every command
to the board passes through, and every gate above it.

## 2. The node: the single choke point

The logic lives in `iii_drone_core/payload/gripper_safety.py`, which has no ROS
dependency. The node wires it to the serial port, to PX4 and to ROS.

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
  with a `message` that names the failed condition) unless one of these holds:
  1. the board reports OPEN in a frame at most 2.5 s old. This is a no-op, or
     it disarms an armed, unlatched magnet;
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

     Leave Cable's push followed by `WaitForPX4Airborne` meets this
     condition. The setpoint arrives every PX4 control cycle, so the node
     subscribes to it only while an OPEN is being decided (one sample, at
     most 1 s) or awaits the board's confirmation, and drops it 5 s later;
     that keeps the Pi's CPU free;
  3. the bench override window is open (section 3).

  CLOSE is never refused. If the link is down or no frame has arrived yet,
  both commands answer ERROR with a message and nothing is written. A CLOSE
  in that state is still recorded, and is written after the first frame.
- **An accepted OPEN the board has not confirmed is withdrawn.** While the
  board still reports CLOSED, the node rechecks the gate on every frame and
  every command period (500 ms). When the gate stops holding (for example,
  PX4 lands or disarms before the gripper releases), the command goes back to
  CLOSE. The board must report OPEN within 2.5 s of the command; if it does
  not, the commanded state says so.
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
  on the gripper command service under the gate, or on the bench service.

The SIM node uses the same rules and constants
(`include/iii_drone_simulation/sim_gripper_safety.hpp`). The Gazebo latch
state stands in for the board, and a status counts as a board frame only
when the Gazebo latch state is fresh. Deactivating the SIM node no longer
releases the latch.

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
  this for every CLI child). The GUI, MCP and Runtime API have no path to it.
  There is no `--dry-run`.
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
    older than 2.5 s;
  - a cable mission mode is active, or the mission status is unknown;
  - the node saw the gripper latch while PX4 reported the aircraft armed (a
    cable landing) and has not seen a ground disarm with the gripper OPEN
    since.

  It logs the request and the OPEN at ERROR level with `BENCH OVERRIDE` and
  the requesting user and host.
- Single use: each run opens once. The node writes OPEN for at most 3 s while
  the board still reports CLOSED. If the board has not reported OPEN by then,
  the node commands CLOSE again.

`iii payload gripper close` sends CLOSE, which is always allowed. A plain
`iii payload gripper open` goes through the node's gate and prints its
reason.

## 4. Gates above the node (defence in depth)

- **Runtime API** (`payload.gripper.open`): refuses OPEN (`forbidden`)
  unless the board reports OPEN in a fresh frame or the fused PX4 state is
  armed and in air. Example message: "Open refused: the gripper reports
  CLOSED and the aircraft is not armed in flight …". The node's responses map
  as follows, each carrying the node's message: REFUSED to `forbidden`, ERROR
  and TIMEOUT to `handler_unavailable`, INVALID to `invalid_request`. CLOSE
  is never pre-gated. In the payload state, a board frame older than 2.5 s
  shows the gripper as `unknown` and makes the domain stale. The state adds
  `gripper_state`/`gripper_state_label` (Open, Armed (waiting for cable),
  Closed (latched), Opening, Unknown), the commanded state and its age, the
  last refusal, `gripper_open_precheck` and `cable_hold_reason`.
- **GUI**: Open and Close can always be sent, as the user wants. The page
  shows the state, the board status age, the commanded state, the last
  refusal and the cable hold. When the Runtime would refuse Open, a note
  "Open will be refused: …" sits next to the button, and the rejection
  appears as a toast. The dashboard card, the Mission page and the status
  bar show the same state.
- **MCP**:
  - `payload.gripper` goes through the node's gate and returns the response
    name, the node's message and the commanded state.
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
- **Legacy tkinter GUI**: Open has been removed, and a refused command shows
  the node's reason.
- **The cable hold on restarts and reboots.** One rule,
  `iii_drone_supervision/cable_hold.py`, is evaluated by the system daemon on
  its ROS inputs and by the Runtime API on its caches
  (`GET /cli/cable-hold`, also `latest.cable_hold` in
  `GET /cli/vehicle/status`). It holds while any of these is true:
  - the gripper reports CLOSED in a frame at most 2.5 s old;
  - Core reports the aircraft on the cable;
  - a cable mission mode is active or runs its tree.

  While it holds, everything below is refused with `III_CABLE_HOLD`, on every
  profile, and `--force` does not override it:
  - the daemon's stop, restart (warm, cold, selected nodes), shutdown,
    service start/stop/restart and the PX4 reboot;
  - the Runtime's runtime commands, the parameter cold restart and constant
    configuration writes, the PX4 reboot and parameter baseline apply, and
    `POST /runtime/daemon/restart`;
  - on the laptop, `iii deploy dev`, `iii deploy missions` and
    `iii host provision`;
  - on the Pi, `iii system daemon stop|restart` and `iii api stop|restart`.

  `iii px4 reboot` is refused with and without `--force`/`--restart-iii`, and
  III is not stopped first. A hold that cannot be read refuses on `real` and
  `opti_track` (`III_CABLE_HOLD_UNREADABLE`). `--force` overrides an
  unreadable vehicle state only while the gripper is known OPEN. Boot and
  start stay allowed: they stop nothing. Supervision's automatic respawn of a
  crashed node is not gated; the node itself is safe to restart (section 2).

## 5. Bench test of the aircraft

- Purpose: verify on the real board, before the first cable landing, that
  nothing in the stack releases a latched gripper.
- Profile: `real`.
- Authority: test conductor and operator.
- Physical safety state, for the whole test:
  - props **off**;
  - aircraft **disarmed** on a stand;
  - flight controller powered;
  - a test conductor (a piece of conducting cable) held by hand at the
    gripper, so a release only drops the conductor.
- Prerequisites:
  - The Pi runs this change: `iii deploy dev --build`, run while the gripper
    is OPEN (otherwise the cable hold refuses it).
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
   hold reports the gripper CLOSED.
2. **Open refused while latched.**
   - GUI Open: refused, with a toast naming the reason (the gripper reports
     CLOSED and the aircraft is not armed in flight). The "Open will be
     refused" note is shown.
   - `iii payload gripper open`: refused with the node's reason.

   The conductor stays held.
3. **Restarts refused while latched (cable hold).** Each of these is refused
   with `III_CABLE_HOLD` and the reason; repeat with `--force` where it
   exists:
   - `iii system restart`;
   - `iii system stop`;
   - `iii deploy dev --dry-run`, then `iii deploy dev`;
   - `iii px4 reboot`;
   - the parameter cold restart on the GUI's Runtime page.

   The conductor stays held and nothing restarts.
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
7. **Bench override.** Run `iii payload gripper open --bench` and read the
   banner. Type something other than the phrase: nothing happens. Run it
   again and type the phrase: the conductor is released. Within about 2.5 s
   the page shows Open. Run it a third time: it opens nothing new (the board
   reports OPEN), and is refused if any check fails.
8. **Close.** Click Close in the GUI: Armed (waiting for cable). Latch the
   conductor again (Closed), then release it with the bench override.
9. **CPU.** On the Pi, check with `top` that `charger_gripper_node.py` stays
   about as busy as before this change; it is busier only for a few seconds
   around an OPEN.

Pass: no unintended release in any step, every refusal names its reason, and
the bench override opens exactly once per confirmation.

Stop at once and do not fly a cable landing if the conductor is released in
steps 2–6, or if the board's status disagrees with where the conductor
really is.

## 6. SIM qualification prompt (workstation)

Never run SIM on the field laptop. Hand this to the workstation:

> On the workstation, build the current `deployment-infrastructure-redesign`
> superproject (submodules per `deps/submodule-lock.txt`) and boot SIM
> (`sim` profile; the simulated charger/gripper keeps its 1 Hz status
> default). Abort on the first error. Record each run with its time and
> result in `docs/sim-qualification-<date>.md`.
>
> 1. Run `reach-charge-leave-experimental`. During Cable Charging, kill the
>    charger/gripper node's process (`pkill -KILL -f sim_charger_gripper_node`)
>    and let Supervision respawn it. Expect:
>    - the vehicle stays latched;
>    - the node log shows
>      `adopted the board's state as the commanded state: close (board
>      reports CLOSED)` and no OPEN;
>    - charging continues;
>    - `/payload/charger_gripper/gripper_commanded` shows command 2 (CLOSE)
>      and board_status 1.
> 2. While the vehicle is perched disarmed in Cable Charging, each of these
>    must be refused and name its reason:
>    - GUI Open;
>    - Runtime `payload.gripper.open`;
>    - MCP `payload.gripper open` (REFUSED, with the node's message);
>    - `iii payload gripper open`.
>
>    Each of these must be refused with `III_CABLE_HOLD`:
>    - `iii system restart`, `iii system stop` and
>      `iii system restart --select-nodes charger_gripper`;
>    - `runtime.parameter_cold_restart`;
>    - `iii px4 reboot` and `iii px4 reboot --force`.
>
>    Also check that `GET /cli/cable-hold` reports `held: true`.
> 3. Leave Cable. Expect, in order:
>    - the push and `WaitForPX4Airborne`;
>    - the gripper OPEN accepted with PX4 airborne (the node log shows
>      `OPEN sent`, with no `refused` or `withdrawn`);
>    - `gripper_commanded` goes from CLOSE to OPEN, and board_status reaches
>      0 within 2.5 s;
>    - the release, then a slow descent;
>    - the cable hold clears.
> 4. Regression, at the 1 Hz gripper status: `reach-charge-leave-experimental`
>    twice in a row, then `inspection-production` for one full cycle (land,
>    charge, leave, resume). Report the CLOSED, on-cable, disarm, push and
>    release timings as in `sim-qualification-2026-12-03.md`. Also report
>    every `OPEN refused`, `OPEN withdrawn` and `not confirmed` line in the
>    charger/gripper log (none are expected in normal runs).

## 7. Known limits

- The board's own behaviour is not verified yet: whether it opens without
  commands (a watchdog), whether a reset releases the gripper, and whether it
  reports CLOSED for jaws closed on air. Bench steps 3 and 4 cover the first
  two. The node cannot make a board that releases on its own safe.
- After a node restart with the board reporting OPEN, the commanded state is
  OPEN, so an armed but unlatched magnet is disarmed. The trees must re-send
  CLOSE before CableLanding and check `gripper_commanded` (R1).
- The PX4 thrust check needs `vehicle_local_position_setpoint`. PX4 publishes
  it only in modes where its position controller runs (Position, Hold,
  Mission, offboard and III's external modes). In Stabilized or Acro, OPEN is
  refused while the board reports CLOSED.
