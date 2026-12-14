# Mission And Behavior Layer

## 1. Mission Package Role

`iii_drone_mission` is the high-level autonomy coordinator:
- wraps behavior trees
- links behavior decisions to maneuver action servers
- manages PX4 mode registration/execution
- provides powerline overview access services

## 2. Main Executables

1. `mission_executor` (lifecycle node)
- Configures TF buffer, mission spec, tree provider, maneuver reference client.
- Starts/stops mission execution and mode integration in lifecycle transitions.
- Exposes `get_mission_catalog` and `select_mission_catalog_entry` services.

2. `powerline_overview_provider` (lifecycle node)
- Subscribes to mapped powerline data.
- Serves/updates stored powerline overview.
- With `pylon_overview_provider`: stores the overviews in WGS84 per profile and
  projects them into the current PX4 origin's world frame on every read; see
  [Stored overviews](field-inspection-operations.md#stored-overviews).

## 3. Internal Mission Flow

Runtime flow implemented by `MissionExecutorNode` + `MissionExecutor`:
1. `mission_executor` loads and verifies the installed `iii_drone_mission` catalog through the ament resource index. Runtime APIs accept catalog IDs only; source paths and environment fallbacks are not supported.
2. `MissionSpecification` resolves the selected catalog entry and its content-addressed YAML/XML assets into:
- `executor_owned_mode` (the key of the mode owned by `GenericModeExecutor`)
- `entries` map (each entry contains `key`, `mode_name`, `behavior_tree_xml_file`, optional `next_mode`, optional `allow_activate_when_disarmed`).
3. `MissionExecutor` creates a `TreeProvider` and one `TreeExecutor` per mission entry key.
4. `ModeProvider` creates one `ManeuverMode` per mission entry key (same keys as tree executors).
5. `MissionExecutor` creates `GenericModeExecutor` with the owned mode from `executor_owned_mode`.
6. On `MissionExecutor::Start()`:
- `GenericModeExecutor::doRegister()` registers executor control with PX4.
- `ModeProvider::Register()` registers each `ManeuverMode` and associates each mode with its corresponding `TreeExecutor`.
- `ManeuverMode::Register()` also calls `/control/maneuver_controller/register_offboard_mode` so maneuver controller can map PX4 mode IDs to your internal mode handlers.
- After registration, each mode's `ControlModeConfigGuard` checks that PX4
  runs it with the control mode it registered (section 7, "PX4 must apply each
  mode's control mode").
7. During flight:
- Activating a mode triggers `ManeuverMode::onActivate()`.
- `onActivate()` starts BT execution with `TreeExecutor::StartExecution()` using the XML from mission spec entry.
- `GenericModeExecutor` advances between modes using `next_mode` from mission spec, and can also inject action-based transitions (arm/takeoff/land/disarm).

### 3.1 Every Activation Starts The Mission From The Beginning

A **run** is one executor activation (`GenericModeExecutor::onActivate()`,
`MissionControl::BeginRun()`): III Mission on the RC switch, the GUI start, or
a QGroundControl selection of the owned mode. A run ends by completion,
failure, abort, or Mission Exit (the pilot's mode change or stick override, a
PX4 failsafe). Activating the mission again, in the air or on the ground and
however the earlier run ended, starts a new run from the beginning; nothing of
the earlier run is resumed, adopted or read again.

`MissionControl::AdmitModeStart()` classifies each mode start:

- **FreshRun**, the first mode start of a run and every standalone mode start.
  The mode never adopts a Core terminal hold. It hovers at the measured
  position (the reference client drops every retained, degraded or stopped
  hold). It waits, holding, until no behavior tree of an earlier execution is
  still being torn down (at most 5 s, then the start fails). It then empties
  the global blackboard and every tree's own blackboard, and asks Core,
  awaiting the answer, to release every maneuver owner this process minted so
  far (`ReleaseConsumerControl`, `REASON_FRESH_RUN`: queued and executing goals,
  terminal holds, object sessions, retained callbacks). Only then does it
  start its tree. A tree an earlier run left running is stopped, never
  resumed. A pending executor-action callback or stay-alive flag of an
  earlier run is dropped. If Core does not confirm the release, the start
  fails closed: the mode holds and PX4 switches to Hold.
- **RunSuccessor**, the executor's next mode inside the same run (for example
  Reach Cable, then Cable Charging). It alone may take over its predecessor's
  live terminal hold (`TryAdoptTerminalHold`, `TerminalHoldTransfer`), so the
  vehicle keeps the predecessor's live correction under the cable. Its tree
  keeps its own blackboard within the run, so a mode that runs again in the
  same run (Inspection Demo after a recharge) resumes its own progress.
- **Refused**, a stale activation processed while a Mission Exit of the
  active run is in progress.

Normal start gates (arming, capability, offboard registration) still apply.
An executor arming retry or deferred completion of an earlier run never acts
on a later one.

## 4. Behavior Tree Execution Model

`TreeExecutor` characteristics:
- Creates tree from XML at runtime.
- Registers custom action/condition nodes into BT factory.
- Ticks with configurable `tick_period_ms`.
- Supports asynchronous ROS action/service wrappers via BehaviorTree.ROS2.

Registered BT nodes include command/decision primitives such as:
- maneuver actions (`FlyToPosition`, `FlyToObject`, `CableLanding`, `CableTakeoff`, `Hover*`)
- payload commands (`GripperCommand`)
- perception/state checks (`VerifyPowerlineDetected`, `SelectTargetLine`, `StoreCurrentState`)
- mission utility nodes (`PowerlineWaypointProvider`, `Update/GetPowerlineOverview`, `ModeExecutorAction`, `LogMessage`)

## 5. Mission Specification

Mission specifications are registered in
`src/III-Drone-Mission/config/mission_registrations.json` (ID, specification,
classification, status, profiles, default profiles), which the package CMake
configuration reads with `iii_register_missions_from_json` and which `iii deploy
missions` also reads. The build produces deterministic local, qualified,
and explicit field-candidate catalogs. Production releases install the qualified
catalog; local development catalogs retain classified test and legacy entries.

Defines:
- `executor_owned_mode`
- mode entries (`key`, display name, BT file, activation constraints, next mode)
- `required_capabilities`: what the mission needs beyond flight control
  (`payload`, `perception`, `overview`; empty for flight basics), see 5.2

The catalog entry is the bridge between operational mode sequencing and concrete
BT XML assets. Each entry and asset is content-addressed and verified before use.

Important behavior:
- `executor_owned_mode` must match an existing `entries[].key`.
- `next_mode` values are mode-entry keys (not display names).
- `behavior_tree_xml_file` is a package-relative logical asset name. Absolute paths, traversal, environment expansion, missing assets, unknown nodes, and node-port mismatches fail catalog generation.

### 5.1 Installing Missions On The Pi Without A Build

A changed specification, behaviour tree or registration reaches the Pi without
a cross-build:

```bash
iii deploy missions --host <pi> --dry-run
iii deploy missions --host <pi>
```

The command fetches the behaviour-node contract, node model and interface
contracts installed with the Pi's Mission package, regenerates all three
catalogs here from the checkout with the same generator, and lists the missions
that differ. It then copies them to a staging directory on the Pi, verifies them
there, keeps the installed catalogs under
`share/iii_drone_mission/catalog-backups/<UTC time>/`, swaps the new ones in,
syncs the Mission source copy, and restarts the runtime services. Like
`iii deploy dev` it needs the aircraft disarmed and landed and an Ethernet
session to the Pi (`--force` only when the session is not Ethernet or that
state cannot be read); see the [vehicle gate](host-provisioning.md#vehicle-gate).

It refuses a change that is not soft: when a source the installed catalog
records as a build input (C++ sources, CMake files, the generator, the runtime
contract) differs in this checkout, or when a tree uses a node or port the Pi's
binary does not have, and asks for `iii deploy dev --build`. A Pi whose Mission
package predates the installed node contract needs one `iii deploy dev --build`
first.
- Experimental entries require explicit field-artifact inclusion and emit a prominent runtime warning. They never enter qualified catalogs.
- Runtime selection is drone state, stored on the vehicle; see [Mission selection](#mission-selection) in section 8.

### 5.2 Mission Capabilities

Payload, perception and overview entities are optional in the system graph
([node graph](runtime-launch-and-node-graph.md), section 2.6): a missing camera,
radar or charger/gripper leaves the system degraded but the mission executor,
custom operations and III Mission running. Each specification therefore
declares the capabilities it needs:

| Mission | `required_capabilities` |
| --- | --- |
| `inspection-production`, `reach-charge-leave-experimental`, `reach-cable-simple-test`, `fault-*` | `payload`, `perception`, `overview` |
| `powerline-approach-experimental` | `perception`, `overview` |
| `field-*`, `opti-track-*`, `ftp-*`, `up-down-test` | none |

The catalog build checks the declaration: a tree that uses a node needing an
undeclared capability fails generation (payload: `GripperCommand`,
`VerifyGripperClosed`, `CableChargingMonitor`; perception: `PLMapperCommand`,
`VerifyPowerlineDetected`, `SelectTargetLine`, `GetGripperAlignmentYaw`,
`CableLanding`, `CableTakeoff`, `HoverOnCable`, `FlyToObject`, `HoverByObject`;
overview: `GetPowerlineOverview`, `UpdatePowerlineOverview`, `GetPylonOverview`;
`NODE_CAPABILITIES` in `mission_catalog.py`).

Supervision passes the executor the profile's optional lifecycle nodes
(`capability_lifecycle_nodes`, `capability=/namespace/node`). The executor asks
each for its lifecycle state every 2 s without blocking (at most one request
per node in flight, ~4 requests/s for the real profile's 8 nodes); a capability
is active while every node providing it answered ACTIVE within the last 6 s. It
uses no transition events, so a node that changes state on its own, activated
before the executor started, or was restarted by supervision is seen within
one poll. A node without a lifecycle service counts as not active (`not
running`), and so does one that does not answer within 5 s (`no answer to
get_state`). A capability no onboard node provides (payload in HIL) counts as
active; without the parameter (`opti_track`, a direct launch) nothing is
refused.

A mission whose capability is not active is refused. The reason names each
node and what its last get_state answer said, and how old that answer is, for
example `mission inspection-production needs perception, which is not active
(cable_camera_manager: inactive (get_state answer 0.8 s ago)); see iii system
status`:

- **selection**: `iii mission select` / Runtime `mission.catalog.select`
  (the executor's `select_mission_catalog_entry` service). The stored
  selection (or the profile default) is restored at start even when its
  capabilities are down; it is refused when started;
- **start from the GUI**: Runtime `mission.activate` lists the reason in
  `activation_rejections` (from `MissionModeStatus.capability_reason`, which also
  carries `required_capabilities` and `missing_capabilities`);
- **III Mission on the RC switch**: the switch mode keeps holding position,
  logs the reason, and does not start the mission for the rest of that switch
  activation;
- **any mode start** (QGC selection included): the executor does not arm or
  schedule, and the mode itself refuses to run its tree, holds, and switches
  PX4 to Hold.

The executor configures without payload, perception or overview: behavior
trees, and with them their gripper, mapper and overview clients, are built only
when a mode runs.

### 5.3 Field Flight-Basics Missions

`field-hover`, `field-maneuvers`, `field-cycle` and `field-mode-loop` are the
outdoor counterparts of the OptiTrack missions, registered for `real`, `sim`
and `hil` (experimental; the real default stays `inspection-production`). They
need no capability. Every target is an offset from the **mission origin** that
their first mode stores (`StoreMissionOrigin`): the ground point under the
vehicle when the mission starts (the take-off point for a mission that takes
off) at the maneuver controller's ground-altitude estimate, and the vehicle's
heading. `OffsetFromOrigin`/`OffsetPathFromOrigin` turn `forward,left,up`
offsets into world-frame targets and yaws; later modes read the origin from the
executor's global blackboard (`@field_origin`), which the executor clears when
a run ends, so a later mode selected on its own fails instead of flying
elsewhere. Conservative limits: 3.0 m to 4.0 m above the take-off point,
targets within 2.5 m horizontally of the origin, FlyToPosition and waypoint
paths at the parameter set's trajectory interpolation limits
(`/control/trajectory_interpolator/interpolation_*`; no tree, mission
specification or custom operation overrides them). The
Mission README has the per-mission geometry. In `real`, select the mission on
the ground (selection needs a disarmed, landed vehicle); III Mission on the RC
switch starts it only while armed.

In the SIM powerline world the vehicle spawns under the lowest conductor,
about 4 m below it. The field missions take their origin from where they
start, so started there `field-mode-loop`'s 4 m corners come within Core's
cable clearance and Core fails the FlyToPosition ("terminal cable clearance
shrank"); start it (and any field mission with corners above 3 m) airborne
away from the corridor, e.g. 12 m out on the entry side. `field-hover`,
`field-maneuvers`, `field-cycle` and `field-endurance-hover` fly from the
spawn.

`field-endurance-hover` (F9 of the field test) takes off unless airborne,
hovers 3 m above the take-off point until PX4 reports its low-battery warning
(`PX4BatteryWarning`, at most 30 min) and lands there.
`powerline-approach-experimental` (P2) flies Reach Cable's approach to the
hover 1.5 m below the target conductor and ends in Hold, without gripper
command or landing; it needs perception and overview only.

Reach Cable, `powerline-approach-experimental` and the other trees that use
`PowerlineWaypointProvider` fly the whole departure route as one blended
`FollowWaypointPath`: through the corridor boundary without stopping, to the
sensing position below the target conductor, where perception starts. They
keep the start heading during transit and fly the turn to the cable axis along
the last segment (`final_yaw`, zero yaw rate where the segment begins and
ends, within `interpolation_max_yaw_rate_rad_s`). Nothing on the aircraft must
face the conductor, so that turn's yaw (`cable_facing_yaw`) is the
cable-facing heading folded to whichever of facing and facing + 180 degrees is
nearer the start heading: the turn is at most 90 degrees, and an exact 90
degree tie keeps the facing heading. A blended corner never cuts into the
corridor: the provider lists in `depart_stop_indices` (and, for Leave Cable's
single return path, `return_stop_indices`) every corner whose blend triangle
would reach into the corridor band below half the top clearance above the
highest conductor; the path stops there instead (the first return waypoint
below the conductor always stops).

**Corridor frame.** Every decision of the approach is made on values that a
few centimetres of overview noise cannot reorder; the stored overview differs
per session (N85, 2026-12-12):

- The corridor band is centred on the middle of the stored conductors' full
  sideways spread and spans `/behavior/inside_powerline_xy_distance_threshold_m`
  either side. When a conductor moves 10 cm, the band moves at most 10 cm. A
  start within the band is inside the corridor.
- Each side's outer column is its outermost conductor plus every conductor
  within 0.5 m of it sideways (a vertical stack). The side's target is the
  column's lowest conductor, the only one reachable from below. Clearances and
  the start's side are measured from the column's outermost lateral.
- The entry side is the side whose target is higher, so there is more room
  under it. Targets within 0.5 m of each other in height tie (horizontal and
  vertical double-circuit lines). On a tie the side the start is on enters,
  and no start is sent over the top for a few centimetres of height.
- The widest lateral gap between neighbouring conductors only places the
  inside-corridor waypoint, where a start inside the band passes between the
  conductors. Gaps within 0.5 m of the widest tie. On a tie the one nearest
  the entry side's outer conductor is used.
- The over-the-top crossing altitude is the highest crossing altitude over
  all stored conductors, so conductors of equal height give the same altitude
  whichever of them counts as the top.

The boundary waypoint lies `/behavior/horizontal_clearance_m` outside the
entry-side outer conductor. It is also at least one
`fly_to_position_blend_radius` (plus twice the arrival tolerance) outside the
band, so the boundary corner's blend stays outside the band and the route does
not stop there (N82). Until N85 the band was centred halfway across the widest
gap. On the SIM line the two widest gaps differ by about 6 cm, so overview
noise split the conductors at either gap. The band then moved 1.6 m, the
boundary waypoint lay 2.0 m or 3.2 m outside the conductor, and the boundary
corner stopped for 0.3 s (W7 5.3). Now it lies 2.4 m outside it with either
overview. On real lines with equal heights the entry side, and with it the
target conductor, was decided by noise. A start outside the other conductor
then crossed over the top. On a vertical stack the upper conductor could be
the target, and its sensing position lay between two conductors.

Which conductor was targeted, and why, can be read from the flight record. The
mission logs one `Corridor frame:` line per route plan. It gives the band
centre and half spread, every conductor's lateral from the centre, the gaps,
the inside-corridor waypoint's gap with the widest and runner-up gap and the
margin, each outer column with its target height, and the entry side with its
reason (`target ... m higher` or `the start's side`). The next line,
`Route <class>: corridor boundary waypoint ... m from the band centre (... m
outside the entry outer conductor)`, names the route class:
`inside_direct`, `inside_same_side_exterior`, `entry_side_exterior`,
`over_top_from_between` or `over_top_from_opposite_side`. Each planned rest is
logged as `depart[i] stops: a blend there would cut into the corridor (blend
triangle entry/corner/exit lateral ... m from the band centre (band +-T m),
z ...)`. Core's `FollowWaypointPath: planned prefix ...` line
ends with `rests at waypoint(s) i of n` or `no rest before the end`, so a dip
of the reference to zero speed reads as planned or as a stall. A blended `FlyToPosition`
(`blend_to_next`) hands over in motion only to another `FlyToPosition`, which
continues from its predecessor's latest reference; Core refuses a
`FollowWaypointPath` there, and the consumer's continuity guard latches the
bounded stop on any velocity step at a handover (never on speed alone). The
approach side and approach point are unchanged. The mission log line
`Under-cable target overview line id` gives `start_yaw`,
`raw_cable_facing_yaw` and the folded `cable_facing_yaw`.
`GetGripperAlignmentYaw` then folds the gripper's alignment to the cable axis
the same way. It takes no live cable axis further than
`/behavior/gripper_alignment_corridor_tolerance_rad` from the corridor axis
the provider outputs (`corridor_axis_yaw`: pylon span, else the stored
overview direction), and none while `pl_dir_computer` reports the camera
direction unavailable; it holds instead (the tree hovers, re-detects and
finally fails into Hold), and the mission status carries the reason as a
degraded reason while it holds.

A start on the far side of the corridor crosses over the top conductor.
`PowerlineWaypointProvider` flies that crossing `/behavior/top_clearance_m`
above the top conductor's highest point, not above the stored line: the
overview stores each conductor as a straight line at the height measured at
one station, and the conductor sags between the pylons and is higher towards
them (0.76 m over the 34 m HCA span). The crossing altitude is the stored top
line plus `/behavior/top_crossing_sag_ratio` × the pylon span from the stored
pylon overview (0.04: 1.4 m at HCA), or plus
`/behavior/top_crossing_unknown_span_sag_m` (1.5 m) without one, plus
`top_clearance_m` (`real` 3.5 m, `sim` 2.0 m). The mission log line
`Over-the-top crossing altitude` gives the terms.

The corridor inspection (`PhaseWaypointProvider`) flies one leg beside each
side, at that side's highest conductor, `/inspection_demo/inspection_clearance_m` outside its
outermost conductor. Its sides follow the same stable rules (N85). The top
conductor is the cross-section reference and belongs to neither side: the
highest conductor, at least 1.5 m above every other one, lying sideways
between the two outer columns. Every other conductor belongs to the side of
the band centre it lies on. Until N85 the top conductor was left out only when
it lay within a quarter of the half spread from the spread's middle, and the
others were split at the widest gap. On the HCA line of 2026-12-08 the top
conductor (236, 3.1 m above the next) lies at 0.31 of the half spread. It
usually counted to the side of 194 and 232, and that leg flew at its height
(24.6 m). In 7 % of 10 cm perturbations of the overview it was left out, and
the leg flew at 21.5 m. Now the leg always flies at 21.5 m, the height of 194,
as on the SIM line. The mission logs one `Corridor sides:` line per route: the
band centre, whether a top conductor was left out, and each side's conductor
count, outer conductor, leg lateral and leg height.

### 5.4 Fault-Injection Exercises

The `fault-*` missions (field test P4) exercise the inspection mission's
fallbacks. Their first mode, `fault_arm`, arms software faults with the
`InjectFault` node, holds 3 s and hands over to the production modes, whose
trees are the production assets themselves. `FaultInjector` makes the nodes
whose inputs a fallback reads act as if that input had failed (a low or
missing charger voltage, a missing charger status, a line not detected, an
unsettled cable yaw, a landing reported aborted, a gripper not CLOSED, a
rejected cable take-off, a missing vehicle state, an operator intent, a close
command not sent, a failed release push, a thrust drop after the open, a
release decision or an OPEN confirmation that never comes).

Every branch of Reach Cable's cable landing (spec 2026-12-11, section
"Landing on the cable") has an exercise. The board-level latch faults cannot
be injected on the aircraft (the board itself reports the latch), so the
simulated board fakes them in SIM (`fault_false_latch` on
`/payload/charger_gripper/sim_board`: `flicker:<pattern>` reports a CLOSED
pattern without holding, `held` reports CLOSED without holding until the next
OPEN), driven by the SIM regression's W9 items with
`reach-charge-leave-experimental`:

| Failure branch | Exercise | Expected end |
| --- | --- | --- |
| A false CLOSED flicker (latch on the first CLOSED, then an OPEN) | SIM: `fault_false_latch` `flicker:1010` and `flicker:1110` | Every attempt fails (any OPEN aborts the push), each releases the gripper (board OPEN) and the next flies back to the staging position; after the last, Hold at the staging position; no PX4 Land |
| A held latch that does not carry the aircraft (failed hold check, the pre-failure re-check) | SIM: `fault_false_latch` `held` | Latch confirmed, the hold check sinks and fails, the CLOSED re-check restarts it at most `cable_hold_check_max_reentries` times, the release decision waits for own-thrust hover, opens, the board confirms; as above to the staging position |
| Retries exhausted | `fault-cable-landing-abort` (also every SIM latch fault above) | All attempts, then back to the staging position and Hold there, gripper open |
| Release deadline (the board reports CLOSED, no own-thrust hover in time) | `fault-release-confirm-timeout` | The gripper is not opened, no further attempt, Hold here |
| OPEN not confirmed by the board | `fault-open-confirm-timeout` | No return to the staging position, no further attempt, Hold here |
| A failure before the landing (line detection, cable yaw, close not sent) | `fault-powerline-not-detected`, `fault-cable-yaw-unsettled`, `fault-gripper-close-not-sent` | No (further) attempt; the release decision secures the gripper; Hold here |
| A latch loss during PX4 Land, and the operator's OPEN in Land | SIM: the GUI's Open on the Payload page during the landing (`reach-charge-leave-experimental`) | The executor switches PX4 to Hold (Mission Exit "cable latch lost"); the operator override opens at once |
| A successful landing (no fault) | `reach-charge-leave-experimental`, `inspection-production` | Straight to PX4 Land, PX4 disarms on its land detector (no mission disarm), the outcome check sees CLOSED, Cable Charging |

Only `fault-*` missions may inject: the catalog build refuses `InjectFault`
elsewhere and keeps `fault-*` missions experimental or test, never a default
and never `opti_track`; at runtime `InjectFault` fails unless a `fault-*`
mission is selected. A fault applies only in the mode it names, for at most
900 s, and every end of a run (completion, Hold, failure, deactivation)
clears it. With nothing armed the nodes behave exactly as before. Faults
never touch PX4, attitude control, arming or a safety check. The Mission
README lists the faults; the field test plan
([field-test-2026-12-04.md](field-test-2026-12-04.md)) lists the exercises.
The new nodes need `iii deploy dev --build` before `iii deploy missions` can
install these missions on a Pi.

## 6. Behavior Tree Assets

Multiple XML trees exist, including:
- takeoff tests
- up/down test cycles
- cable landing/takeoff workflows
- on-cable/leave-cable workflows
- Groot model definitions

The trees encode robust patterns:
- retries
- fallback sequences
- staged approach/failback behavior
- mapper mode changes (start/pause/freeze/stop)
- gripper state handling

### Gripper safety on the cable

The magnetic gripper is armed by the close command: the charger/gripper board
keeps reporting OPEN until a conductor enters and the gripper latches, then
CLOSED. The board reports at 1 Hz without a stamp, so the stack judges it by
receive time. **Latched** means a CLOSED frame received at most 2.5 s ago
(two and a half board periods); a missing or older status is unknown and never
latched. Core publishes it in `CombinedDroneAwareness.gripper_latched` (with
`gripper_status_age_s`), uses it for the on-cable location and for the cable
landing's success; Mission's `VerifyGripperClosed` applies the same rule. The
charger/gripper node publishes the state it commands on
`/payload/charger_gripper/gripper_commanded`; a commanded CLOSE counts from a
fresh (at most 2.5 s old) republished sample only.

The rules, enforced in the trees (lint: `test/test_gripper_safety_tree_lint.py`
in the Mission package), in Core and in the mode executor:

| Rule | Where |
| --- | --- |
| R1 the close (arm) command is sent and verified before every cable landing | Reach Cable sends `GripperCommand` close, then `VerifyGripperCommanded` (the node commands CLOSE, fresh) before `CableLanding`; Core refuses a cable landing without a fresh commanded CLOSE and a fresh board frame (the goal rejection names the reason); the custom-operation `cable_landing` is refused for the same reason |
| R2 no disarm until the gripper for sure reports CLOSED, only through a normal PX4 landing | Core's CableLanding succeeds only after a confirmed latch and a cable hold check; Reach Cable sends PX4 Land only straight after that success, and the executor's Land gate refuses a Land on the cable without the board's held latch and Core's agreement; no tree sends a disarm: the vehicle is disarmed only through a PX4 landing, by PX4's land detector, which the trees wait for without a deadline (lint: `test_no_tree_sends_a_disarm`); Leave Cable's Land on the cable follows a `VerifyGripperClosed` (confirmed and held latch); no forced disarm anywhere (the tree node and the executor refuse `force_disarm`); a disarm requested outside the trees (the executor's action) is sent only while PX4 reports landed or maybe landed and Core reports the gripper latched (or the vehicle on the ground), and PX4 itself accepts it only when landed |
| R3 the gripper never opens before the aircraft flies with upward thrust | `CableReleaseGate` before the open on the cable; `CableLandingReleaseDecision` before the open after a failed cable landing (the board reports OPEN, or PX4 confirms own-thrust hover); the charger/gripper node's own OPEN gate |
| R4 after the gripper opens the aircraft descends slowly | CableTakeoff: one jerk-bounded quintic 1.5 m down (`/behavior/target_cable_distance`) at most 0.45 m/s, 0.5 m/s^2, 1 m/s^3 (the trajectory interpolator limits) |
| R5 never disarmed with the gripper open | the disarm rule above; after the open, `GuardCableRelease` re-closes and holds, never disarms |

### Landing on the cable

`reach_cable_tree.xml` (spec 2026-12-11, cable landing rework): up to
`/behavior/cable_landing_max_attempts` (3) `CableLanding` attempts in total
(`CableLandingAttempts`), the first included. The first attempt approaches the
staging position (the live cable yaw, FlyToObject and HoverByObject 1.5 m
below the conductor); every later one flies back to it with FlyToObject
(never CableTakeoff, so the checks before a cable take-off are unchanged).
Each attempt then sends `GripperCommand` close, `VerifyGripperCommanded`
close (3 s) and `CableLanding`.

`CableLanding` (line PID) ascends at `cable_landing_line_pid_ascent_velocity`
(0.2 m/s, a vertical velocity setpoint) to the conductor. Its end changed after
the false cable landings of 2026-12-08 (flight review S1, section "Cable latch
confirmation" of [Charger/Gripper Safety](charger-gripper-safety.md)):

1. **Approach.** The line PID climbs to the conductor, never slower than
   `cable_landing_stall_min_commanded_ascent` (0.05 m/s), also while it
   centres. Contact, and with it the push, is the first of: any fresh CLOSED
   frame (anywhere), the gripper at `cable_landing_gripper_capture_z`, or a
   stall near the conductor (the climb below
   `cable_landing_stall_velocity_fraction` (0.5) x the commanded one for
   `cable_landing_stall_hold_s` (0.3 s)).
2. **Latch push.** A bounded upward acceleration push:
   `cable_push_thrust_over_hover` (1.3) x the hover thrust measured in free
   flight before the landing, capped at `cable_push_max_thrust`, ramped at
   `cable_push_jerk`. The line PID's velocity setpoint pushed only about
   1.1 x hover in the field (PX4's `MPC_Z_VEL_P_ACC` 4 x a 0.2 m/s error), too
   little to latch. On a latch (the board's first fresh CLOSED frame, or with
   `cable_latch_use_closed_window` the CLOSED window) the push goes on for at
   least `cable_latch_min_push_s` (2 s) from the first CLOSED frame; then the
   latest frame must still be CLOSED, and any OPEN aborts it. The rise guard
   (`cable_push_rise_guard_*`) only ends the push; during the minimum push
   with the gripper CLOSED it goes straight to the hold check.
3. **Cable hold check.** Ramped down to hover, the thrust is reduced in
   `cable_hold_check_stages` (4) stages of `cable_hold_check_stage_duration_s`
   (0.5 s) to `cable_hold_check_min_thrust_fraction` (0.8) x the measured
   hover thrust, held for `cable_hold_check_final_hold_s` (1 s). A sink of
   more than `cable_hold_check_max_sink_m` (0.15 m) or faster than
   `cable_hold_check_max_sink_velocity_m_s` (0.3 m/s), PX4 not reducing its
   thrust, or any OPEN frame fails it. The ramp from the push down to hover
   (and every other push ramp) stays within the executor's reference
   continuity envelope at its 0.2 s setpoint period (about 1.9 m/s^3;
   `docs/charger-gripper-safety.md`, section 1), and after the latch the
   conductor's visibility no longer matters.
4. **Pre-failure re-check.** Before the landing fails (no CLOSED within
   `cable_landing_latch_push_timeout_s` (6 s), the rise guard without a latch,
   an OPEN during the minimum push, a failed hold check), Core re-checks the
   gripper: still CLOSED restarts the hold check, at most
   `cable_hold_check_max_reentries` (2) times; otherwise the landing fails.
5. The landing succeeds only when the hold check passed with the gripper
   still CLOSED. A failed landing ramps any push down to hover and holds
   position on the aircraft's own thrust; it never leads to a Land, and Core
   accepts a FlyToObject back to the staging position right after it.

The deadline still bounds the approach: the latch push starts within 8 s of
capture height, 15 s of the near-conductor zone and 60 s of the landing
start. A landing that did not succeed is never taken as a landing because the
board reports CLOSED. A fresh commanded OPEN or UNKNOWN during the landing
aborts it too (a stale commanded state does not).

After a successful `CableLanding` the tree goes straight to PX4 Land (only
the PL mapper freeze, a service call, lies between them): no wait, no
`HoverOnCable` and no `VerifyGripperClosed` before the Land. The mode
executor refuses a Land at the cable (a cable mode, Core's awareness on the
cable or latched, or a fresh CLOSED frame) without a confirmed latch from the
board and Core's agreement, and while that Land runs a latch loss (an OPEN
frame, a silent board, or Core reporting the latch no longer confirmed)
switches PX4 to Hold and ends the mission (Mission Exit "cable latch lost").
`mission_done_select_mode: land` selects Hold at the cable. PX4 Land
completes when its land detector reports landed (the gripper holds the
vehicle); only PX4 disarms, after `COM_DISARM_LAND`: the tree sends no
disarm and waits for PX4's with no deadline (`VerifyDisarmed`). Reach Cable
then ends only with the gripper latched (`VerifyGripperClosed` with
`current_latch_only`: the current CLOSED run, so an earlier attempt's flicker
and its OPEN do not count): a vehicle
whose gripper let go comes down to the ground under PX4 Land, PX4 disarms it
there, and Reach Cable fails instead of handing over to Cable Charging.

A failed `CableLanding` (Core holds the aircraft in position on its own
thrust) runs the release decision, `CableLandingReleaseDecision`:

- the board reports OPEN in a frame received after the failed attempt ended
  (an OPEN is always real, so the gripper holds nothing): the gripper is
  commanded OPEN at once. A frame from before the attempt ended is no
  evidence, however fresh: the board reports about once a second, and the
  gripper may have latched since its last frame (soak-4b S018, 2026-12-13:
  the last frame, OPEN, was 0.8 s old, the gripper had latched 0.36 s
  before the attempt ended, and the decision opened it). The decision waits
  for the board's next frame; a board silent for
  `/control/maneuver_controller/cable_landing_board_fresh_frame_wait_s`
  (1.5 s, read at each tick; Core's CLOSED re-check waits as long) is logged
  and counts as not known OPEN;
- the board reports CLOSED (or no frame since the attempt): the gripper is commanded
  OPEN once PX4 reports the aircraft hovering on its own thrust (armed; not
  landed, maybe landed, in ground contact or free fall; at least 0.8 x the
  hover thrust) for 1 s without a break, within
  `/behavior/cable_landing_release_confirm_timeout_s` (5 s, read at each
  decision). When that elapses the gripper is not opened, no further attempt
  is made, and the mode fails into Hold where the aircraft is.

The OPEN is retried for 4 s (8 x 500 ms): the charger/gripper node's own OPEN
gate may refuse it at first (one OPEN frame is not yet a confirmed release,
or the node has no fresh PX4 thrust sample yet). An OPEN still refused after
that ends the attempts in Hold where the aircraft is, like the deadline.
After the OPEN the aircraft leaves the conductor only once the board
confirms the release (`WaitCableLandingReleaseConfirmed`: fresh OPEN frames
over a board period, as for a cable take-off, all received after the OPEN
command; earlier OPEN frames never confirm it), within
`/behavior/cable_landing_release_confirm_timeout_s` from the OPEN; a board
that still reports CLOSED by then ends the attempts in Hold where the
aircraft is (no FlyToObject: flying away could drag the conductor). This
holds for every attempt, the last one included.

With the gripper open the next attempt flies back to the staging position,
re-arms with a verified CLOSE (R1) and lands again. After the last attempt
(`/behavior/cable_landing_max_attempts`, read at each decision) the release
decision runs as above, the aircraft flies back to the staging position and
the mode fails into Hold there. A failure before an attempt's `CableLanding`
(the powerline detection, the approach, the return to the staging position,
the R1 close) ends the attempts: the same release decision secures the
gripper and the mode fails into Hold where the aircraft is.

### Timing of the trees

Every tree's waits and bounded windows (`VehicleDelay` around a retried
check, `VehicleSleep`, and the gripper and release nodes' timeouts) run on the
behavior tree node's clock through `VehicleNow`: simulation time in SIM, so a
simulation slower than real time keeps every window as long in simulated time
(BT.CPP's `Delay` and `Sleep` run on the wall clock and cut them short), the
steady clock on the aircraft as before. The tree lint refuses `Delay` and
`Sleep` in any tree.

### Leaving the cable

`leave_cable_tree.xml` arms the vehicle only with a confirmed latch, while
the gripper still holds the conductor, then pushes it up against the conductor
before opening the gripper:

1. `HoverOnCable` with `cable_release_push="true"` commands the vertical axis as
   an upward acceleration, `/behavior/cable_release_push_acceleration`
   (default 3.0 m/s^2). PX4 turns an acceleration setpoint into thrust = hover
   thrust x (1 + a/g), so the push force is set by that value. A velocity
   setpoint would not bound it: the conductor stops the vehicle, the velocity
   error never closes, and PX4's integrator winds thrust up to its maximum. The
   push requests PX4 takeoff with a small acceleration
   (`cable_push_takeoff_request_acceleration`) and ramps to the target at
   `cable_push_jerk` only while PX4 applies it: its land detector reports the
   vehicle airborne and its position controller commands thrust
   (`/fmu/out/vehicle_local_position_setpoint`). Far above the ground PX4
   reports airborne as soon as it arms, while its spool-up still commands zero
   thrust, so the land detector alone is not enough. The sustained action
   succeeds when the push is established (Core logs the hover thrust PX4
   assumes), and the push then continues until CableTakeoff takes over (its
   reference is kept up to 20 s). It fails if PX4 does not apply it within
   `cable_push_start_timeout_s` or stops applying it; its ERROR line then
   gives PX4's land detector, thrust and acceleration setpoint, and names
   PX4's not-taken-off idle (thrust 0, 100 m/s^2 down). PX4 takes an upward
   setpoint of an external mode as a take-off request only while the mode
   runs with PX4's offboard control flag: Leave Cable's arm and push depend
   on the mode's registered control mode (section 7). Pressed against the
   conductor the vehicle does not move; once nothing holds it (the gripper
   opened, or it slipped off), a rise faster than 0.3 m/s for 0.1 s or 0.3 m
   above the push start turns the push into a zero vertical velocity hold for
   the rest of the push (`CablePushRiseGuard`), so it never accelerates upward
   without bound; a rise before the push is established fails it.
2. `CableReleaseGate` requires, without interruption for 1 s (10 s timeout):
   PX4 armed; its land detector not landed, maybe landed, ground contact or
   free fall; its thrust at least 0.8x the hover thrust (Core's measurement in
   `CombinedDroneAwareness.measured_hover_thrust`, else the hover thrust PX4
   assumes) and at least 0.15; and at least 5 s since PX4 armed and took off
   (`COM_LKDOWN_TKO` 3 s + `COM_SPOOLUP_TIME` 1 s + 1 s: PX4's failure detector
   may disarm within its lockdown after takeoff). PX4 does not publish
   parameters over uXRCE-DDS: these are PX4's defaults, which the real and
   opti_track baselines do not override. Samples older than 2.5 s (land
   detector, vehicle status) and 1 s (thrust) count as unknown.
3. Only then does `GripperCommand` open the gripper (the charger/gripper node
   gates OPEN again). `WaitGripperReleaseConfirmed` then waits until the board
   confirms the release as Core does before it accepts a take-off (two
   consecutive fresh OPEN frames over at least 0.9 s), held 0.2 s so Core has
   the same frames, within 6 s; only then is CableTakeoff requested (a short
   retry covers a refusal racing the last frame). Not confirmed in time: no
   take-off, the gripper is re-closed and Leave Cable fails into Hold. Until a
   take-off is accepted,
   `GuardCableRelease` checks PX4 before every tick: disarmed, landed, maybe
   landed, ground contact, thrust below 0.8x hover or stale samples for 0.25 s
   halt the take-off attempts, re-close (arm) the gripper and fail Leave Cable
   into Hold. Nothing disarms. A take-off that is never accepted re-closes and
   holds the same way.

If step 1 or 2 fails, or the open is refused, the gripper stays closed (CLOSE
is re-sent); with the latch confirmed and held since Leave Cable started (the
conductor has carried the disarmed aircraft while it charged) the vehicle lands on the conductor
under PX4 Land and is disarmed only by PX4's land detector (the tree sends no
disarm and waits for PX4's without a deadline), and Leave Cable fails. Not
latched: no Land; Leave Cable fails into Hold.

PX4 cannot declare the vehicle landed during the push: from takeoff it needs
thrust near idle plus a commanded descent, and the push commands neither.

The push force does not rely on PX4's `MPC_THR_HOVER` (which PX4 restores on
every disarm). Core measures the thrust the vehicle actually hovers at from
PX4's commanded thrust in steady free flight before the cable landing
(`HoverThrustMeter`), reads the hover thrust PX4 assumes once the push starts
(thrust / (1 + a/g)), and sizes the acceleration so PX4 commands
`cable_push_thrust_over_hover` (1.3) times the measured hover thrust, capped at
`cable_push_max_thrust` (0.95). Without a measurement (e.g. after a restart on
the cable) it pushes at the configured acceleration and warns. CableTakeoff
still starts from PX4's assumed hover thrust, so an untuned `MPC_THR_HOVER`
makes it sag (about 20 cm at 14% low, 55 cm at the 0.5 default in SIM): tune it
on the aircraft before flying cable releases.

Every SIM and HIL endurance run judges each release from the PX4 flight logs
(`scripts/workspace/cable_release_ulog.py`, `cable_release_report.json`): land
detector clear until CableTakeoff, push thrust above hover and below
saturation, no vertical motion while pressed, and no CableTakeoff sag.

## 7. PX4 Integration Positioning

Mission package uses `px4_ros2_cpp` and custom mode executor wrappers.
It is not only consuming telemetry; it attempts to own/drive mode behavior through explicit mode registration and action requests (arm/disarm/takeoff/land patterns in BT nodes).

### PX4 must apply each mode's control mode

px4_ros2 sends a mode's control mode (the flags of its setpoint type: offboard,
position, velocity, altitude, climb rate, acceleration, attitude, rates,
allocation) once, as one `config_control_setpoints` message right after the
mode registers. PX4 subscribes to that topic best-effort over uXRCE-DDS and
never asks for it again. When the message is lost, PX4 runs the mode with its
default flags for the rest of the registration: without the offboard flag.
In flight nothing shows it, but PX4's multicopter position controller takes a
mode's upward trajectory setpoint as a take-off request only with that flag,
so a mode that arms on the ground or on the cable never gets thrust: PX4 stays
in its take-off state machine's ready-for-takeoff state at zero thrust. (PX4's
own stick override would need the flag only with `COM_RC_OVERRIDE`'s offboard
bit, which the real and opti_track baselines do not set; III's stick takeover
does not depend on it.) Soak-5 S014
(2026-12-13, SIM) was this: Leave Cable registered at an activation without
its control mode, armed on the cable, and its push failed after 8 s.

`ControlModeConfigGuard` (`include/iii_drone_mission/px4/control_mode_config_guard.hpp`,
used by every `ManeuverMode`, III Mission and the Custom Operation mode)
compares PX4's `/fmu/out/vehicle_control_mode` with the registered flags while
PX4 runs the mode and sends the registered `config_control_setpoints`
again, every 0.5 s, until PX4 applies it. It logs a WARN at the first
mismatch (`PX4 runs <mode> (nav_state N) without the control mode the mode
registered (offboard 0 (registered 1))...`), a WARN every 5 s while it lasts
and an INFO when PX4 applies it. While the mismatch lasts the mode executor
refuses an arm (`Arming rejected: PX4 runs <mode> ...`); Leave Cable's arm
retry (8 attempts, 1 s apart) follows the repair. Each `vehicle_control_mode`
sample is judged with the `vehicle_status` of its own PX4 commander cycle
(PX4 publishes the status right after it), so switching out of the mode never
reads as a mismatch; the cycle that switches to the mode is not judged either,
since PX4 may publish the previous mode's flags in it (W7 n89-a, 2026-12-13).
The first judged cycle is PX4's next republish, at most 0.5 s after the switch,
so a lost control mode is repaired about 0.5 s after the mode starts (Leave
Cable arms 2 s or more after it starts).

## 8. Catalog Operations

The operator surface is the III CLI:

```bash
iii mission status
iii mission list
iii mission list --all
iii mission show inspection-production
iii mission select inspection-production
iii mission select --default
```

Read commands return catalog IDs, hashes, classification, profile compatibility,
dependency identities, default/override state, and readiness without target
filesystem paths. Selection is a retained runtime mutation and is accepted only
when mission/custom-operation state is fresh and idle; real and opti-track
profiles additionally require fresh PX4 state, a disarmed landed vehicle, and a
maintenance-safe navigation mode.

### Mission selection

The selected mission is **drone state, persisted on the vehicle**. The GUI, the
CLI and MCP only read it from the drone and ask the drone to change it.

- **Where.** The mission executor stores the selection (catalog ID and entry
  hash, the profile, the time) in `<state dir>/selection.json`: the
  `III_MISSION_STATE_DIR` directory, else `~/.local/state/iii/mission` of the
  user the runtime runs as (`iii` on the Pi). It lives outside the deployed
  workspace, is written atomically (temporary file, fsync, rename, fsync of the
  directory) and so survives GUI reloads, Runtime API and daemon restarts, III
  shutdown and boot, reboots and power cycles. No file means the profile
  default.
- **Restore.** Every executor start (`iii system start`, a restart of the
  executor) restores the stored entry when it is still installed with the same
  entry hash and available in the running profile. Otherwise the profile
  default runs: the executor logs a WARN with the reason (no longer installed,
  changed since it was selected, another profile, not available in this
  profile, unreadable file, does not configure), removes the stale record and
  reports the reason in the mission status (`selection_source` `fallback`,
  `selection_note`). The entry hash covers the catalog's whole source state,
  so a rebuilt or redeployed catalog (`iii deploy missions` included) counts as
  a change.
- **Reset to the profile default** happens only through:
  - `iii mission select --default`, the GUI's **Reset to default**, Runtime
    `mission.catalog.select` with `default: true` and MCP
    `mission.select_catalog_entry` with `use_default`. These remove the stored
    selection;
  - `iii deploy dev` and `iii host provision`, which remove it on the Pi before
    they restart the daemon (deploy: stage `mission selection reset`).
- **Status.** `MissionModeStatus` (and the Runtime mission domain's
  `specification`) report `selection_source` (`default`, `selected`,
  `restored`, `fallback`), `selection_note`, `selection_persisted` (false when
  a selection was applied but could not be stored: it is lost at the next
  restart) and the last refused selection with its time
  (`last_selection_refusal`). `iii mission status` prints them; the GUI shows
  the selected mission and the mission status in a header on every page.
- **Arming and refusals** (arming-hold audit D3). While a selection is applied
  the executor holds arming at III's arming authority (an operation hold,
  owner `mission_executor/mission_selection/<n>`, ttl 10 s, refreshed every
  3 s, released when the selection is applied and stored, and ending after
  60 s at the latest even if the selection hangs). After placing the hold
  it refuses the selection when PX4 reports the vehicle armed or in the air, on
  every profile; on `real` and `opti_track` it also refuses when vehicle status
  or the land detector is missing or older than 2.5 s. The executor is the
  lowest layer every entry point passes through; the Runtime API keeps its
  fuller gate above it (nav state, mission or custom operation running), and
  MCP selects through the Runtime API. A selection is made only on the
  ground, where the hold matters, so it fails safe: when the authority does
  not accept the hold within 1.5 s (no authority, its service not there, no
  answer) the selection is refused and nothing is changed; the refusal says
  why and the executor logs it.
- **Memory** (N93, soak-4b S022). A selection rebuilds the mission executor
  (trees, modes, clients) on whichever executor thread takes the service call
  (one thread per CPU: 4 on the Pi 5, 32 on the workstation), and the catalog
  query the operator tools make around it builds the catalog document on
  another; each briefly uses several MB there. glibc keeps what a thread frees
  in that thread's arena, so every executor thread that once served one held
  about 8-10 MB of free memory: soak-4b's mission_executor, one process for 29
  activations, grew 240 -> 398 MB, in one step at most selections and flat in
  flight, while its live heap stayed about 40 MB. The retention is bounded
  by the executor threads: about 4 x 10 MB on the Pi 5, reached after a few
  selections, and about 32 x 10 MB on the workstation. A selection loop on the
  workstation reproduced it (211 -> 401 MB over 31 selections; `malloc_trim`
  then 401 -> 243 MB). After every selection that reached the rebuild,
  applied or refused, and after every catalog query made where a selection
  could be (no mission running, the vehicle disarmed and landed), the
  executor returns its free heap to the system (`malloc_trim(0)`, 5-60 ms:
  it holds each arena's lock meanwhile, so never in flight) and logs it on
  the `mission selected` line (an INFO line before a refusal, DEBUG after a
  catalog query), for example `; 8.1 MB of free heap returned to the system
  (resident 236.6 -> 228.5 MB; heap in use 39.2 MB, free in the allocator
  121.4 MB; 27 ms)`. With it the same loop grew 217 -> 234 MB over 31
  selections, and 217 -> 246 MB over 100, its growth per selection falling
  from 0.7 to 0.1 MB (the heap in use rose 36.8 -> 42.9 MB, 135 KB per
  selection at first and 9 KB at the end: caches filling, not a leak). A
  `heap in use` that keeps rising over the selections of a
  flight record is a leak; the flight's `resources.jsonl` has the RSS and
  threads of every process at 1 Hz.

`iii system boot` performs a simulation-only source/install preflight. It verifies
the installed local catalog and its source-state attestation, runs an incremental
`iii_drone_mission` build when drift is detected, and refuses to launch if the
rebuilt catalog remains stale or invalid.

Qualified ARM64 builds replace the local catalog with the production-only
qualified reduction and remove all local/field variants. The shared GC/drone
release manifest and each component bundle manifest bind the same logical catalog
hash; the release manifest also binds the exact `catalog.json` and source-state
hashes. Field catalogs may include onboard-compatible experimental IDs only via
explicit materialization and retain the experimental warning in catalog and
runtime state.
