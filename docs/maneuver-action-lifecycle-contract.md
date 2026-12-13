# Maneuver Action Lifecycle Contract

This contract covers the `maneuver_controller` scheduler, maneuver action
servers, mission BT action clients, and queue-clear behavior.

## States

- `queued`: A maneuver has been accepted by a maneuver action server and stored
  in the scheduler queue, but it is not yet the scheduler current maneuver.
- `accepted_not_executing`: ROS action goal was accepted/deferred, but
  `goal_handle->execute()` has not been called yet.
- `current`: The scheduler has popped the maneuver from the queue and assigned
  it as `current_maneuver_`.
- `executing`: The scheduler has called `Maneuver::Start()`, which calls
  `goal_handle->execute()`, and the maneuver server may publish feedback and
  references.
- `canceling`: The ROS action goal is canceling or the scheduler has decided to
  terminate the maneuver unsuccessfully.
- `terminated`: The maneuver has been marked done with success or failure.
- `queue_cleared`: Queued-but-not-current maneuvers were removed.
- `controller_stopped`: The lifecycle node is stopping or cleaning up.

## Invariants

- Only the scheduler owns queue/current promotion.
- Only one maneuver may be current at a time.
- `ClearManeuverQueue` clears queued maneuvers only. It must not cancel or
  mutate `current_maneuver_`.
- A stale retained reference callback from a completed hover maneuver must not
  clear a successor maneuver during handoff.
- A maneuver action server must never throw through the process because of a
  ROS action state transition. If a deferred goal must be terminated while it is
  still accepted but not executing, it must be moved through a valid ROS action
  transition or the transition failure must be logged and contained.
- Mission/custom PX4 mode layers must keep setpoint publication continuous
  while armed and active, even if maneuver reference acquisition fails.

## Queue Clear Semantics

`ClearManeuverQueue` is a handover primitive. It is used on mission/custom
activation and deactivation to discard pending work from a previous owner. It
does not imply that the currently executing maneuver should stop.

If a caller needs to stop the current maneuver, it must use the corresponding
ROS action cancellation path or switch PX4 ownership so the active mode can
perform controlled recovery.

## Terminal Position Tracking And Ownership

A stopped `FlyToPosition`, cable-aware position approach, or nonrepeating
`FollowWaypointPath` keeps its original nominal target and arrival tolerance.
After the planned stationary endpoint, Core may apply a bounded position-error
integral correction. This addresses an estimated velocity bias that otherwise
leaves a persistent position error in the downstream position/velocity loop.
Measured state is never replaced with the corrected command.

`TerminalPositionTrackingController` limits the correction to a 0.4 m ball,
0.1 m/s speed, 0.2 m/s² acceleration and 0.5 m/s³ jerk. Each committed segment
is a smooth rest-to-rest polynomial. The cable-aware maneuver further limits
the correction by its existing cable-clearance policy. Ordinary waypoint
maneuvers retain their existing geometry and guards; these bounds do not imply
a new physical cable-clearance guarantee.

A correction held at the edge of its ball for 3 s (the vehicle cannot reach
the target, for example because it is held by an obstacle) fails the hold as
`terminal tracking exhausted its correction authority (<ball> m) with the
vehicle <error> m from the target`. Only a safe radius that drops below the
emitted correction or its committed segment target fails it as `terminal cable
clearance shrank below the active correction path`. The offsets are
single-precision vectors, so the comparison allows 1e-6 m: a correction capped
exactly at the ball's radius has a float norm a few ulps above it (0.4 m is
0.40000000596 m), which until 2026-12-12 failed a merely saturated hold as a
clearance shrink (soak-2 S008).

## Straight-Path Conductor Guard

`FlyToPosition` flies a straight, cable-unaware line, and a waypoint path
starts with a straight entry leg from wherever the vehicle is to its first
waypoint. Goal admission (`CanExecuteManeuver`) refuses such a leg when it
passes a conductor of the stored powerline overview closer than
`/control/maneuver_controller/straight_path_min_cable_distance_m` (1.0 m in
every profile; 0 disables the guard). A leg that starts or ends nearer than
that to a conductor (a departure from the cable, an approach that ends below
it) may not pass it closer than its nearer end. The start is the scheduler's
expected start: the vehicle's position, or a queued predecessor's target. The
conductors are the cable-aware planner's model (infinite lines along the
powerline direction, without sag); the overview is read from
`/mission/powerline_overview_provider/get_powerline_overview` at admission,
without waiting for the service, so a profile without a stored overview flies
as before. The waypoint legs after the entry leg come from the mission's
clearance-aware waypoint provider and are not checked.

The refusal is the goal rejection reason (`/control/maneuver_controller/goal_rejections`,
shown by the Custom Operation): the conductor, the closest distance, where
along the leg, both end distances, and the remedy
(`cable_aware_fly_to_position`, which plans an A* path around the conductors).
A refused goal never takes control: the Custom Operation's cleanup leaves the
client's hover reference as it was (nothing is stopped, no WARN beyond the
refusal itself). The MCP deploy workflow applies the same rule
(`validate_direct_path_clearance`, guard distance read at use) before it flies a
straight leg to a target inside the cable clearance, refuses such a leg when no
overview is stored, and fails the step with the Custom Operation's error, which
carries this refusal reason (`tools/III-Drone-MCP/README.md`).
Until 2026-12-12 a staging fly-to from where the previous activation had
landed flew through the lowest conductor and hung the SIM vehicle on it
(soak-2 S006).

## Transit Following Error

The straight-path guard knows only the stored conductors. An obstacle the
overview does not show (an unmapped wire, a mis-registered overview, a tree)
can still hold the vehicle while its maneuver's reference runs on: the
reference is a function of time, not of where the vehicle is. Until
2026-12-12 nothing noticed. In soak-2 S006 (flight 2026-12-12_08-40-45Z) the
vehicle hit a conductor 14 s into a FlyToPosition and hung on it, tilted,
for 47 s; the reference ran on for 41 s, up to 7.7 m ahead, and the maneuver
failed only 51 s in, when terminal tracking ran out of correction authority.

The in-transit following-error guard compares, at every reference the
maneuver streams (20 Hz), the reference position with the measured vehicle
position. When the distance stays above
`/control/maneuver_controller/transit_following_error_limit_m` (2.5 m) for
`/control/maneuver_controller/transit_following_error_duration_s` (2.0 s),
the maneuver fails. Both parameters are read at every evaluation (an operator
change applies to the running maneuver); either at 0 disables the guard.

Watched (`ManeuverServer::transitFollowingErrorPhase`):

| Maneuver | Watched phase | Not watched |
|---|---|---|
| FlyToPosition | the straight leg | terminal tracking |
| CableAwareFlyToPosition | the planned A* path | the planning hold before the path arrives, terminal tracking |
| FollowWaypointPath | the path | terminal tracking |
| FlyToObject | the object approach | a failed or stopping object session |
| HoverByObject | the object hover | a failed or stopping object session, its failure hold |

Never watched: a maneuver that does not enable the guard (Hover,
HoverOnCable, CableLanding with its push, hold check and latch, CableTakeoff);
any reference while the vehicle is not in flight (takeoff and landing on the
ground), on a cable (latching, charging, hover on cable), not armed or not
offboard; a paused stream (the consumer's reference-loss stop owns the
vehicle); a controlled cancellation stop; outside an execution. The time
above the limit restarts after any unwatched reference or a gap of more than
1 s between observations, and after a rebase.

Terminal tracking does not start while the vehicle is farther than the limit
from the stationary endpoint (FlyToPosition, CableAwareFlyToPosition,
FollowWaypointPath; one INFO line `terminal tracking waits`): its 0.4 m
correction could not reach the vehicle, and its committed rest would keep
pulling a held vehicle toward the target. The guard keeps watching the
endpoint reference and fails the maneuver if the vehicle does not close in.

When it trips, the maneuver controller logs one ERROR line (once per goal),
complete enough to read the event from the flight record alone: the maneuver
and its request id, the phase, the following error, its peak and how long it
stayed above the limit, the time into the maneuver, the vehicle and reference
positions, the distance to the target, the reference speed, the vehicle's
velocity and attitude, the likely cause and the action taken. For example:

```text
fly_to_position (request mri1-d19b534c7f0dfc5d67c61304c1ef9cc0-0000000000000004) stopped following
its reference (straight leg): 3.39 m behind it (up to 3.39 m) for 2.0 s, more than the 2.50 m
transit following-error limit for 2.0 s; 21.8 s into the maneuver, the vehicle at [-1.34, 0.53,
2.40] m, 7.95 m from its target [4.89, -4.34, 1.71] m, the reference at [1.33, -1.53, 2.06] m
(0.45 m/s), vehicle velocity [0.01, -0.02, 0.01] m/s, attitude roll 35.7 deg pitch -11.3 deg yaw
71.0 deg; the vehicle has stopped (0.02 m/s) while its reference moved on (0.45 m/s): it is most
likely held by an obstacle, such as a conductor or a tree that the stored overview does not show.
Action: the maneuver fails (TRANSIT_FOLLOWING_ERROR) and the vehicle holds its measured position
[reason_code=TRANSIT_FOLLOWING_ERROR]
```

(SIM, 2026-12-12, flight 2026-12-12_11-50-42Z: S006's crossing flown again
with the straight-path guard off. The vehicle hit the conductor 14.2 s in;
the error passed 2.5 m at 19.9 s; the guard tripped at 21.8 s and the action
failed at 22.2 s, 8 s after the contact instead of 37 s. The setpoint moved to
the measured position and the vehicle, hung tilted on the conductor, held
within 0.15 m of it for the next 25 s.)

A vehicle that still moves but falls behind is named as likely wind, too little
thrust or an obstacle it drags against. The same text is published on
`/control/maneuver_controller/goal_rejections` under the goal's request
identity, and the Custom Operation's failed result carries it
(`underlying maneuver action failed: <reason>`).

How the maneuver ends:

- FlyToPosition, CableAwareFlyToPosition, FollowWaypointPath (and an object
  maneuver without a tracking session): the action fails at its next
  evaluation (`failed after <t> s [reason_code=TRANSIT_FOLLOWING_ERROR]:
  TRANSIT_FOLLOWING_ERROR`). The client's stop
  on the failed result hovers at the measured position
  (`ManeuverReferenceClient::StopManeuver`): the vehicle holds where it is
  instead of chasing the reference. In a mission the action's failure branch
  runs; in a Custom Operation the operator gets the failed result.
- FlyToObject, HoverByObject with an object session: the session fails with
  the reason; its bounded command stop and failure hold end the action as any
  other object failure does (section "Object Approach Tracking"). The stop
  starts from the last command, so this hold is near the reference, not at
  the vehicle.

### What it means in the field

On `real` and `opti_track` the guard is the only in-flight check that the
aircraft is actually following Core's reference. A real snag (a wire the
overview does not show, a branch) is cut off `limit / reference speed +
duration` after contact: 4.2 s at the field's 1.14 m/s cruise, 7.6 s at 0.45
m/s. The vehicle is then commanded to hold where it measures itself, so
PX4 stops pushing against the obstacle. The guard does not free a tangled
aircraft: the operator takes over (PX4 Hold or Position, then a manual
release or landing). A false trip in the field (a sustained gust that keeps
the aircraft more than 2.5 m behind for 2 s) ends the maneuver with a hover
in place, the same outcome as any other maneuver failure; the mission's
failure branch or the operator continues. If the field shows false trips,
raise `transit_following_error_limit_m` from the GUI (it applies at once);
0 switches the guard off.

The record holds what is needed to read a trip without SIM ground truth: the
ERROR line (`logs/` and `/rosout` in the bag), the reason message on
`/control/maneuver_controller/goal_rejections`, and the following error
itself, reconstructable from `/control/maneuver_controller/reference_stream`
(20 Hz while a maneuver streams; the maneuver, request, state and terminal
flag of every reference) against `/fmu/out/vehicle_odometry` (about 100 Hz,
with attitude). `real` and `hil` record every topic; the `opti_track`
recording lists both since 2026-12-12 (it recorded only the bare reference
before). PX4's ULog has `vehicle_local_position_setpoint` against
`vehicle_local_position` as a second source.

### Calibration

N77, 2026-12-12. Field data first, SIM second; the following error is the
distance from the reference (or PX4's position setpoint) to the measured
position, in the watched maneuvers (bags) or in III's external modes
(ULogs), airborne:

| Source | Data | Largest following error |
|---|---|---|
| Real field day 2026-12-08, bags with the reference stream | 10 flights | 0.39 m (FlyToPosition at 1.14 m/s); FollowWaypointPath 0.37 m, FlyToObject 0.19 m, HoverByObject 0.11 m; never above 0.5 m |
| Real 2026-12-04 to 2026-12-08, PX4 ULogs (setpoint vs. position, external modes) | 32 logs; 11 with external-mode flight (all 2026-12-08), 929 s | 0.31 m; never above 0.5 m |
| OptiTrack 2026-12-01 to 2026-12-07, PX4 ULogs (external modes) | 42 logs; 2 with external-mode flight, 59 s (the lab flights were mostly PX4 Position and Hold; the OptiTrack bags recorded no reference stream) | 0.15 m |
| SIM, int3 flight data 2026-12-11/12 and the soak-1/soak-2 evidence (W7, soak, Custom Operations) | 63 flights | 0.30 m in normal flight (CableAwareFlyToPosition); FlyToPosition 0.14 m, FollowWaypointPath 0.25 m, HoverByObject 0.10 m |

Every larger error was a conductor contact, all in SIM: S006 (7.7 m, hung
47 s), 2026-12-12_00-30-38Z (6.3 m, hung 14 s, then freed at 4 m/s),
2026-12-11_19-37-15Z (4.6 m, hung 8 s), 2026-12-11_20-17-06Z (3.2 m, knocked
off, above 2.5 m for 1.2 s), 2026-12-11_05-23-47Z and _19-51-26Z (1.8 m and
1.6 m, freed within 4 s), and a FlyToObject held below a conductor in
reach-cable-simple-test (1.6 m vertical, 2026-12-11_12-06-15Z). The defaults
follow:

- 2.5 m is 6.4 times the largest normal field error (0.39 m, outdoors at the
  field's top speed). A steady wind adds a lag that PX4's velocity loop
  integrates away; gusts add transient errors well below 2 m at our speeds
  (at most 1.2 m/s). Contacts that the vehicle shakes off (the 1.6 to 1.8 m
  cases) do not trip it.
- 2.0 s rejects a knock-off that recovers (above 2.5 m for 1.2 s) and still
  fails a hung vehicle promptly (above).
- The field data hold no snag, so the trip side is calibrated on SIM
  contacts only; the 2026-12-08 field day had little wind data. Watch the
  first windy field days: each flight's largest following error is in its bag
  (`reference_stream` against `vehicle_odometry`, as above).

The same values are in both tracked defaults (`real`, used by `real` and
`opti_track`; `sim`, used by `sim` and `hil`).

## Cable-Aware Planner Clearance

`cable_aware_fly_to_position` (the deploy workflow's staging fly-to, and the
SIM harness's) plans an A* path, or a deterministic side or top detour, that
keeps `/control/trajectory_generator/cable_aware_clearance_m` (2.0 m in SIM
and HIL, 2.5 m on the real profiles) to every stored conductor, then streams a
smoothed or piecewise-linear trajectory along it. Before it streams, the
planner validates that trajectory against the same clearance and refuses it
otherwise. Both sides use the same measurement
(`iii_drone_core/control/cable_clearance.hpp`): a conductor is an infinite line
along the horizontal powerline direction, every distance is computed in double
precision, and a straight piece of path counts by its exact closest approach,
not by samples. A start inside the clearance, such as below a conductor after
a cable take-off, may escape: the path may stay as deep as the start (less
0.05 m), within two clearances plus one grid cell of it along the conductor.

The numeric allowances are fixed, in metres, and far below anything physical:

- the planner plans 1 mm beyond the clearance (`kPlanningMarginM`), so that
  references interpolated in single precision along a planned edge stay
  outside it. Up to a start or target that itself lies inside that millimetre,
  the path may come as close as that terminal, never closer than the
  clearance;
- the validation accepts 0.1 mm below the clearance (`kValidationToleranceM`)
  as single-precision rounding of such a terminal;
- a cable-aware target is admitted only when it lies at least the clearance,
  plus the arrival tolerance
  (`/control/maneuver_controller/reached_position_euclidean_distance_threshold`:
  0.1 m in SIM and HIL, 0.2 m on the real profiles), plus 1 mm from every
  conductor: 2.101 m in SIM and HIL, 2.701 m on real and OptiTrack. The
  terminal hold keeps its commanded position 1 mm outside the clearance and
  fails once the measured position is not, and the vehicle counts as arrived
  anywhere within the arrival tolerance, so the whole arrival ball must lie
  outside the clearance. A closer target is refused at goal admission, at
  once, with the distance and the required distance; until 2026-12-12 it was
  flown and the hold failed on ordinary arrival error ("measured cable
  clearance is invalid or exhausted"; N76 SIM: a target 2.023 m from
  conductor 4, the vehicle 0.055 m off it on arrival, 1.989 m from the
  conductor). The MCP target precheck applies the same rule. The hold's
  failure now names the measured, target and required distances.

Until 2026-12-12 the planner sampled its A* edges 0.25 m apart and the
validation sampled the trajectory elsewhere: an edge could pass a few
millimetres closer to a conductor between two samples, and the planner refused
its own path at once (SIM int2 2026-12-12_12-43-20Z: "reference 21 of 77 ...
is 2.00 m from line 3 (clearance 2.00 m)"). From a start inside the clearance
the A* search could also end at its first expansion: it started from the
start's grid-cell point, up to 0.43 m away and possibly deeper inside than an
escape allows, so whether a staging from the take-off point planned depended
on where the grid fell ("A* failed to find a cable-safe path" 0.2 s in, W7
2026-12-12). The search now starts from the exact start. A refusal now names the reference
or the segment, the closest point, the distance and the required distance to
five decimals with the shortfall in millimetres, the conductor's point and
direction, the start's distance to it, and the path the trajectory follows
(direct, A* with its expansions, or which detour), and an A* failure names
both terminals with their nearest conductors, the search and why each detour
was refused, so the record alone shows the geometry.

### Altitude floor

A cable-aware path never descends below its altitude floor: the ground
estimate (Ground Estimate, below) plus `/control/maneuver_controller/minimum_target_altitude` (0.5 m in
SIM and HIL, 1.0 m on the real profiles), the same altitude every target must
have. When the start or the target is lower than that (a goal admitted with
`ignore_altitude`, a start right after take-off), the lower of the two is the
floor. The maneuver controller sends the floor with the planning request
(`ComputeReferenceTrajectory.has_altitude_floor`, `altitude_floor_m`); the A*
grid's bottom is the floor, and the deterministic detours never go lower than
their terminals. Paths under a conductor above the floor and over the top stay
open.

Until 2026-12-12 the grid reached 3 m below the lowest terminal or conductor,
and the shortest way from one side of a low corridor to the other went under
the lowest conductor at ground level: N79's SIM series (int2
2026-12-12_14-42-34Z) planned the crossing from 7.07 m on the negative side to
2.50 m beside the lowest conductor (2.44 m up) down to z -0.06 m, and the
vehicle flew it at z 0.00 m, along the ground. With the floor the same
crossing goes over the top (19.5 m instead of 16.2 m). On the real profiles
this matters wherever the lowest conductor hangs less than the clearance plus
the floor above the ground. The floor is in the plan summary on the start
line (`floor z`).

## Ground Estimate

Every minimum-altitude check measures from one number, the maneuver
controller's ground estimate: a target's `minimum_target_altitude`
(FlyToPosition, CableAwareFlyToPosition, every FollowWaypointPath waypoint,
FlyToObject), the cable-aware planner's altitude floor, the fly-to-object and
hover-by-object floors and the reference-loss stop. The mission's take-off and
`StoreMissionOrigin` read it too. Core has no terrain model and no downward
range sensor, so the estimate is the altitude at which the vehicle last rested
on the ground, disarmed (the mean of the last `ground_estimate_window_size`
samples, one every `ground_estimate_update_period_ms` of the odometry samples'
own times). Every odometry sample is offered whatever the drone location;
the first disarmed sample after a flight is evaluated at once. Until the first rest
after Core starts it is 0 m, the height of the local frame's origin, which
PX4 sets where its estimator started (normally on the ground at power-on).

It is the ground at the last landing or take-off point, not under the target.
On flat ground (the SIM world, a flat field) the two are the same. On sloped
terrain a target far from the take-off point can be closer to the ground
below it than `minimum_target_altitude` says, or further; the check guards
the ground around the take-off point and catches targets given in the wrong
frame, and nothing guards terrain elsewhere. Line work flies far above the
minimum (the 12-08 line's conductors are 18.6 m up or more).

A vehicle also rests disarmed where the ground is not, so a rest is learned
only when it is plausibly the ground:

- never while a cable target is set, the gripper reports a latch, or the
  awareness places the vehicle on the cable (a cable landing; a hover on the
  cable that ended and cleared its target while the latch holds; a Core
  restart on the cable);
- after a flight (any arming since the last learned rest), not when the rest
  lies more than `/control/maneuver_controller/ground_estimate_max_rise_m`
  (1.0 m, every profile; read at each sample, 0 learns every rest off the
  cable) above the estimate. The vehicle then sits on a conductor, a pylon or a
  structure, usually put there by a PX4 Land. A lower rest is always learned
  (the vehicle cannot rest below the terrain), and so is every rest the
  vehicle is carried to by hand without arming.

Each rest is logged once by the maneuver controller: `Ground estimate:
learning from the rest at world (x, y, z) m` (INFO), `not learning the rest
... on the cable` (INFO), or `not learning the rest ... m above the estimate
after a flight, more than ground_estimate_max_rise_m` (WARN). Every
minimum-altitude refusal, the fly-to-object clamp and the cable-aware start
line name the estimate with its source and age, e.g. `ground estimate 0.000 m
(learned resting disarmed at world (0.12, -0.03, 0.00) m, last sample 312.4 s
ago); not learned: the rest at world (3.15, 18.60, 2.29) m 25.3 s ago, 2.30 m
above it, after a flight (a conductor, pylon or structure)`. A mission
take-off from a rest the estimator held climbs its take-off altitude from the
rest, not from the lower ground (`GenericModeExecutor`, `Take-off to ... m
AMSL` line).

Until 2026-12-12 every disarmed rest without a cable target was learned. In
SIM soak-4 (S011, int3 21:48Z) the soak's operator end (PX4 Hold, then Land
at the current inspection waypoint over the line) descended through
conductor 2 and came to rest on conductor 4, 2.3 m up. The estimate became
2.29 m and the next activation's staging target, 1.62 m up beside the line
and flown in every earlier activation, was refused: `Target altitude -0.677 m
above ground estimate 2.294 m is below minimum 0.500 m`. The same rule made a
vehicle whose hover on the cable ended (target cleared, latch holding) learn
the conductor's height as ground and then report itself on the ground. The
soak harness now moves off the line before its Land (the soak runner's
README).

Until 2026-12-13 a sample was also taken only while the awareness's
`has_found_initial_location_` held. A disarmed vehicle above the landed
threshold (on a conductor, on terrain higher than the take-off point) toggles
it on every location update, and both a vehicle status and an odometry update
run one, so whether such a rest was evaluated at all depended on how PX4's
messages interleaved (a lock-step test never evaluated it; the wall-time test
failed 3 of 6 runs). In the field that could leave a rest on terrain up to the
rise limit unlearned, or a rest on a conductor without its WARN.

**In the field.** A PX4 Land (RC or QGC) over the line can put the aircraft
on a conductor; the WARN line says so, and the estimate keeps the ground it
took off from. Landing on terrain more than 1 m higher than the take-off
point keeps the lower ground: the minimum-altitude checks then measure from
the take-off point, which the refusal line shows.

## Cable-Aware Planning Start-Up

The plan is part of the cable-aware fly-to's start-up. On its first update the
maneuver fixes an anchor and holds it while the trajectory generator plans:
the predecessor's terminal rest command when it continues from one, otherwise
the measured position and yaw when planning began, at rest. The plan starts
exactly at the anchor. When it arrives, the stream continues from the hold
into the planned path without a jump, however long the plan took, and the goal
is planned once. Only a rebase (a bounded stop after a reference fault) plans
again.

Until 2026-12-12 the hold followed the measured state (position and velocity)
at every update, so the vehicle drifted freely while it planned (about 0.1 m/s
in SIM; in the field it would drift with the wind), while the plan started
where planning began. A slow plan therefore began 0.3 to 0.74 m from the last
hold reference; the consumer's continuity envelope (0.25 m) rejected it, ran a
bounded stop and rebased, and the rebase planned again from the new position
(N79 SIM series 1, int2 2026-12-12_14-59-38Z: one goal planned four times, in
6.2, 6.5, 7.2 and 7.4 s; the consumer's ERROR `reference violates continuity
envelope after 0.184 s ... position 0.736/0.251 m`). The plans were slow
because the runtime is a Debug build and the planner ran unoptimized.

Planning time is bounded by
`/control/trajectory_generator/cable_aware_planning_time_limit_s` (5.0 s on
every profile, read at every plan). The planner checks its deadline inside
every search (every 256 expansions), at each stage boundary (after the
cross-section search, its lift and check, the 3D search, before the detours,
trajectory generation and validation) and once more at the end, so a plan that
took longer than its limit never succeeds, whichever way it was planned; past it
the plan fails, and the goal fails with the reason on
`/control/maneuver_controller/goal_rejections` (the Custom Operation's failed
result shows it): `initial cable-aware trajectory generation failed after
<t> s: CableAwareTrajectoryPlanner: planning exceeded its <limit> s time limit
(/control/trajectory_generator/cable_aware_planning_time_limit_s) after <t> s,
during <the A* search | the deterministic detours | trajectory generation |
trajectory validation | the end of planning | ...> [failed: <the plan
summary so far>]`. The unit tests drive the limit with an injected clock
(`CableAwareTrajectoryPlanner::SetPlanningClock`), not with the wall clock.

If no answer arrives 2 s after the limit (a lost request or response), the
maneuver fails with `the initial cable-aware trajectory did not arrive within
<t> s`. While it plans, the transit following-error guard does not watch.

The record shows every plan. The maneuver controller logs two lines per plan:
`Launched initial cable-aware A* request <n> for request <id>; holding <the
anchor> at [x, y, z] ... (altitude floor z <f> m, planning time limit <l> s)`
and, when the trajectory arrives, `Initial cable-aware trajectory <n> for
request <id> ready after <t> s; streaming planned references. Plan: <summary>`.
The summary names the path (direct, A* with its waypoints, or which detour),
the A* expansions and their limit, the grid (cells per axis, resolution, cells
checked, floor), the path length, the trajectory (piecewise-linear or
LLS-smoothed, references, duration), the clearance, and the planning wall and
CPU time. The ready line is a WARN when the start-up took longer than 1 s. A
plan number above 1 means the goal was rebased. The trajectory generator also
logs a WARN for any computation over 0.5 s, with the summary.

### Planner speed

Measured on N79's recorded series (42 plans, start and target as flown) and on
two 64 m synthetic crossings, one plan at a time on one pinned workstation core
(AMD Ryzen 9 3950X); the Pi 5 is approximated by the same core limited to a
third of its time in 1 ms CFS periods (`docker run --cpuset-cpus 30
--cpu-period 3000 --cpu-quota 1000`), about the single-core ratio of a Cortex-A76
at 2.4 GHz to this core:

| | Workstation core, before | after | Pi 5 estimate, before | after |
|---|---|---|---|---|
| Recorded worst case (s2, `to_activation5_start_outside`, 35-waypoint A*) | 2.94 s | 0.013 s | 9.9 s | 0.041 s |
| 64 m low crossing (before: under the lowest conductor at ground level, 46431 expansions; after: over the top) | 23.1 s | 0.11 s | about 70 s | 0.39 s |
| 64 m crossing from above to the low side (before: A* exhausted its 50000 expansions, then a detour) | 24.8 s | 0.019 s | about 75 s | 0.057 s |

The planner (`src/control/cable_aware_trajectory_planner.cpp`) is compiled at
`-O2` in Debug builds (`III_DRONE_OPTIMIZE_CONTROL_KERNELS`, with the
interpolator and the stop kernels): about 100 times faster. Its A* search keeps
its nodes in flat arrays over the bounded grid (a hash map above 4 million
cells) instead of four hash maps, uses the 3D octile distance as its heuristic
and breaks ties toward the deeper node (half the expansions), reads the
conductors' direction once per plan, and validates each candidate trajectory
once. The clearance checks are unchanged: every plan still passes the exact
validation above. A plan is single-threaded: one core for its duration, so the
Pi's peak is one of four cores for about 0.04 s for the recorded worst case.

SIM (int2, 2026-12-12, N84): N79's series again (flights 2026-12-12_16-49-14Z
and _16-55-52Z: from the take-off point, across, beside the lowest conductor,
over the top, the entry fixtures, soak-2 activation 5's start, random
targets), the pylon survey's legs with the way down cable-aware to the
corridor side, twice (_17-17-00Z), and one inspection-production cycle
(_17-31-54Z): 21 cable-aware goals, each planned once, ready 0.045 to 0.051 s
after the request (the maneuver's 50 ms update; the plans themselves took at
most 0.023 s), no continuity fault, every goal succeeded. The trajectory
generator used 4 to 7 % of a core on average, at most 21 % (N79's series:
14 to 16 %, at most 106 %).

### Long crossings: the cross-section search

The conductors are modelled as infinite parallel lines, so the clearance is the
same in every cross-section of the corridor. A shortest path is therefore a
shortest path in the cross-section (cross-corridor position and height),
lifted with its along-corridor travel spread evenly over its length; each
lifted piece is straight. The planner searches the cross-section first (an
8-connected A* at the grid resolution, its floor the altitude floor, its
expansion budget at least its own cell count). Its size depends on the
corridor's width and height, not on how far the flight goes along it. From a
start inside a conductor's clearance the path escapes in its own cross-section
before the along-corridor travel starts, so the escape keeps its along-corridor
allowance. Every lifted piece passes the exact planning check; if one does not,
or the overview gives no common conductor direction, the 3D A* above runs as
before, then the detours.

Until 2026-12-12 only the 3D search ran: its box grows with the distance
between start and target, and a 64 m SIM crossing already used 36,500 of its
50,000 expansions. Measured with the same benchmark (one workstation core; Pi 5
estimated as above), 3D search alone against the cross-section search:

| Crossing | 3D search alone | Cross-section: workstation | Pi 5 estimate |
|---|---|---|---|
| SIM low crossing, 100 / 150 / 200 m | 0.17 s / ran out, no plan / ran out, side detour | 0.008 / 0.010 / 0.014 s | 0.027 / 0.036 / 0.064 s |
| SIM top-to-low crossing, 100 / 150 / 200 m | ran out, side detour (all three) | 0.012 / 0.010 / 0.014 s | 0.024 / 0.039 / 0.058 s |
| SIM along the corridor beside it, 100 / 150 / 200 m | ran out, no plan (all three) | 0.003 / 0.006 / 0.007 s | 0.013 / 0.019 / 0.021 s |
| Real 12-08 line, crossing at conductor height, 110 m | ran out, no plan | 0.008 s | 0.027 s |
| Real 12-08 line, at conductor height, 200 m across and 100 m along | ran out, no plan | 0.012 s | 0.049 s |
| Real 12-08 line, at conductor height, 45 m across and 300 m along | ran out, no plan | 0.011 s | 0.036 s |
| Recorded SIM worst case (above) | 0.018 s, 4,200 expansions | 0.001 s, 320 expansions | 0.004 s |

The real line is the stored overview of 2026-12-08 (`flight-data/real/overviews/powerline_overview.yaml`:
four conductors 18.6 to 25.5 m above the capture origin, 2.5 m clearance, the
floor at 1 m). A crossing under its lowest conductor, or over its top, is a
direct path there. Every plan keeps the clearance by an independent exact
measurement of each straight piece (`LongCrossingsPlanInTheCrossSectionWithinTheirClearance`).
SIM (int2, 2026-12-12): N79's series again (flights 2026-12-12_18-21-30Z,
_18-27-11Z) and the pylon-survey legs twice (_18-33-59Z): 20 cable-aware goals,
each planned once (ready after one 50 ms update), 13 through the cross-section
search with 14 to 298 expansions, no continuity fault, every goal succeeded.
The flown paths have fewer corners than the 3D search's: the along-corridor
travel no longer follows the grid. The plan summary names the path
`cross-section A* path` with its expansions; its grid reads
`<cross cells>x1x<height cells>`.

The trajectory generator serves its requests in a reentrant callback group:
a cable-aware plan never holds up another maneuver's interpolation request
(each planner serves one request at a time). It fetches the stored powerline
overview only for a new plan; until 2026-12-12 it fetched it for every
sampling request, 20 times a second while a cable-aware fly-to streamed.

### What it means in the field

On `real`, `opti_track` and `hil` the Pi runs the same Debug build: a crossing
like the recorded worst case took about 10 s to plan there and could be planned
several times before the vehicle moved, drifting with the wind meanwhile. Now
the vehicle holds its anchor for well under 0.1 s and flies the plan once. A
plan that cannot finish within 5 s fails the goal with its duration; the
mission's failure branch or the operator continues, and the vehicle holds its
anchor. If the field shows slow-plan WARNs, the plan summary on the line says
which search was slow.

Core owns the live `TerminalTrackingHold` after the ROS action finishes.
Successful action metadata still names the original target. A mission or
custom-operation client must retain the live command instead of substituting
the nominal target or current measured position. Cross-mode transfer uses
`TerminalHoldTransfer`: a fresh applied reference, the exact request and stream,
and a bounded offer/claim exchange identify the successor. Only the mission
executor's next mode inside the same run transfers; a new run (and a standalone
mode start) never queries or claims a hold. It releases every owner the
process minted before it (`ReleaseConsumerControl`, `REASON_FRESH_RUN`, awaited
before its tree starts) and starts from fresh measured state
([mission layer, section 3.1](mission-and-behavior-layer.md)). A different target
first quiesces the correction and seeds its planner with the acknowledged finite
rest command. Same-target Hover retains the controller. Delayed predecessors
must not clear or report failure against the successor's ownership.

The scheduler owns whether and when a maneuver started. Worker completion reports
apply the terminal outcome to that same request without replacing its start
state or timestamps with the worker's pre-start copy. A never-started cancellation
remains unstarted and cannot establish retained command ownership.

When an action returns control, Core finalizes the exact retained callback before
publishing its availability; it does not wait for the next scheduler tick.
A transfer query during this same-owner finalization may report
`terminal callback finalizing`. Clients may wait for that specific transition
within their existing deadlines. Wrong owners, invalid generations, degraded
holds and stale acknowledgements remain failures. A degraded owner may retain
its finite stop command without becoming eligible for transfer.
Transfer queries observe callback ownership, execution and completion validity
together, serialized with token finalization and successor publication. They
must not mix observations from opposite sides of a completion transition.
A short action may finish before its newly published command generation receives
its first applied acknowledgement. An exact, fresh generation in that state
reports a pending transfer; the client may wait within its existing handoff
deadline. No transfer succeeds until the acknowledgement arrives. This does
not extend deadlines or admit stale acknowledgements, invalid generations or
degraded holds. Finite handoff seed commands use the producer's ROS clock.

A degraded terminal is the maneuver's own failure, not a reference failure:
Core finished the committed stop of a failed or cancelled terminal and holds
its finite rest, and every maneuver server fails its action on it. The client
holds that rest without the maneuver-failure callback; the action reports its
failure and the behavior tree runs its failure branch (Core refuses successors
until the degraded owner is retired, as above). The same holds when the
degraded terminal ends an owned object stop (a failed `FlyToObject`). A
terminal without a committed stop (`STATE_TERMINAL_UNRECOVERABLE`), a degraded
command that is not at rest, and an object stop that Core never applies or
completes remain reference failures: the emergency hold halts the tree.
A reference fault that begins after the action's node reported its terminal
(its stop is pending) settles the bounded stop and hovers, as when the action
ends during the recovery; there is nothing to rebase.

`FlyToObject` must satisfy its original arrival predicate and establish
that the consumer has applied its own current command generation before the
action succeeds. A current-generation initialization command establishes that
ownership; it is not proof that a final target command was delivered. Published
but unacknowledged commands, predecessor acknowledgements and stale or negative
acknowledgements cannot satisfy this condition. Existing reference-loss and
cancellation behavior remains in force; a producer pause alone is not an
action-abort deadline.

Same-target Hover carrying a terminal tracking hold must also establish that
its own current generation has been applied before reporting success. An
unsustained Hover must not complete immediately and leave its caller waiting
for the next control tick inside a shorter retention-query deadline. Ordinary
Hover and sustained-duration behavior remain unchanged; this ordering rule
does not extend acknowledgement or retention deadlines.

A stop requested while the client's last applied sample of the exact request
is still an `ACTIVE` terminal hold is deferred, not applied: Core owns that
command and ends a failed or cancelled hold in its committed rest. The action
result can overtake the stream sample that reports this rest, so the client
records the deferral (one INFO line) and completes the stop when it applies
the `STATE_TERMINAL_DEGRADED` rest of that request, exactly as when the rest
arrives first: the client hovers on that applied rest. A deferred stop never
completes for another request.

Result cleanup must not report a handover complete while its request remains
pending because a predecessor's bounded terminal stop was deferred. The client
preserves the applied command and unresolved identity, reports refusal, and the
mission action propagates the existing ownership failure instead of reporting
behavior-tree success or dispatching another goal.
If a successor never becomes available, a failure callback must likewise retain
an exact still-applied terminal command rather than replacing it with measured
position. Repeated timeouts do not authorize that replacement. Explicit control
release and the existing Core stop/degradation paths remain responsible for
retiring the owner.

Native PX4 Hold ends that continuity contract. Fresh, advancing vehicle-status
evidence of Hold after the external-owner epoch retires only the matching
completed owner, callback and stream. Missing or stale status is insufficient,
and a newer execution or consumer claim fences the old evidence. Retirement
records the previous hold phase and failure reason without clearing action
outcomes or mission fault latches. The next mission activation starts from
fresh measured state (it releases, never adopts). This also applies when the old
hold degraded before the Hold status arrived; its old command is never treated
as continuously applied through native control.
Retirement and callback ownership changes share one serialization boundary.
Repeated consumer claims preserve the latest external-mode transition fence;
a delayed native-Hold observation cannot clear a newer owner.
Any fresh PX4-native navigation state (Hold, Land, RTL, manual; never OFFBOARD
or an external mode) qualifies, and the same rule retires a completed
non-sustained Hover/HoverByObject/HoverOnCable callback that the idle count
would otherwise keep publishing (for example across a native Land handoff).
A claimant's own external transition observed fresh at CLAIM time, and newer
than every earlier owner's transition, arms its epoch like an execution begin.
An executing maneuver is never retired this way; its acknowledgement loss still
pauses or fails as before. Retirement logs one INFO line.

FWP completion additionally requires the original position/yaw gate and an
acknowledged finite rest command. The planner fixes the acceleration of its
stationary start and nonrepeating final endpoint within jerk projection. A
final Blend waypoint without a successor still ends at rest, as required by
the existing zero terminal-speed rule; periodic loop seams retain their moving
boundary. `EstimatedPositionStopProof` measures the
total three-dimensional position travel over a full second, followed by the
existing settling dwell, with the existing speed and yaw-rate limits. Unique
source timestamps, fresh receipts and an unchanged estimator reset counter are
required; repeated polling cannot advance the proof. This avoids treating a
biased EKF velocity magnitude as conclusive evidence that a stationary position
estimate is moving. It does not establish independent physical rest or absolute
GNSS accuracy.

Planned cancellation of a moving FWP retains the existing bounded stop profile.
After the same applied-rest and position-history proof, it retains the finite
stop command without enabling integral tracking. The BT action waits for the
canceled result before handing off to the next mode. Missing or stale ownership,
a failed proof, or unavailable transfer service must fail the operation; halt
failure is recorded without throwing through tree teardown.

Stale state, estimator resets, exhausted correction authority or nonconvergence
cause terminal tracking to stop integrating and finish its committed segment.
The terminal stream reports degradation after reaching that segment's rest
endpoint. An invalid clock that prevents this stop is an explicit unrecoverable
state. Neither case authorizes an automatic reset of continuity checks or a
successful mission transition. Absolute position bias still requires independent
relative perception or another navigation reference; terminal tracking alone
cannot correct an unobservable error.

PX4's odometry reset counter aggregates position, velocity and heading resets.
Core compares it with fresh, source-matched `VehicleLocalPosition` reset-type
and origin metadata. Only a proved heading-only increment may preserve the
position integrators' continuity identity; position, velocity, origin, source
reversal or missing evidence retain the bounded fault-stop behavior. Both
awareness and world-to-drone TF publish the unshifted PX4 local position (with
the existing axis conversion), matching Mission feedback and setpoints. A
qualified heading correction still changes the **raw** reset counter and
restarts the measured one-second rest proof; it never certifies physical rest.

## Object Approach Tracking

`FlyToObject` and its following `HoverByObject` share an
`ObjectTrackingSession` on every profile: cable landing always runs the line
PID, which supports its command-seed transition. A fly-to-object replanned from
a stopped state (rebase) continues without the session and interpolates to the
live target.
The original live object target, filtered nominal
target, tracking correction and commanded target remain distinct. Arrival,
feedback and successful results refer to the original nominal target; the
correction never changes the mission's requested stand-off or arrival tolerance.

The session estimates persistent command-to-measured-position error from fresh,
unique odometry and its own current command. It applies a slow bounded offset
upstream of `bounded_positional` interpolation (trajectory mode 4). The bounded
interpolator preserves outgoing position, velocity and acceleration on retarget
and certifies its polynomial against the configured translational and yaw
derivative limits. Ordinary interpolation and cable-takeoff selection keep
their existing behavior.

Successful compensation can leave a nonzero difference between commanded and
measured position: that difference is the offset needed to make measured
position reach the nominal target. Nonconvergence checks must distinguish this
expected offset from uncompensated error. Neither a distant final target during
legitimate transit nor elapsed action time alone proves a tracking failure.

The session continues through FlyToObject's successful object-hover callback
and the subsequent explicit HoverByObject request. An empty maneuver queue does
not retire an exact still-owned object-hover callback. Successor initialization
uses the retained finite command, binds the new request/execution and requires
a real current-generation applied acknowledgement before immediate completion.
Old callbacks, acknowledgements or action results cannot recover ownership.
The reference stream identifies this ownership with `object_tracking_active`;
it does not label the moving session as a stationary terminal hold. Successful
FTO/HBO completion requires acknowledgement of a command carrying that marker,
not an earlier initialization command. The client keeps the acknowledged live
object stream when the action completes; the nominal result remains metadata.
Unmarked ordinary approaches retain their existing completion behavior.
An explicit stop of a retained object stream uses the existing ACK channel's
`STATUS_OBJECT_STOP_REQUESTED` and preserves the exact active request/stream.
The request must refer to recent actually applied object-command evidence;
it does not itself advance or refresh applied acknowledgement state. Core owns
the certified stop, reports `STATE_OBJECT_STOPPING` while emitting it, and
publishes `STATE_OBJECT_STOPPED` only at its finite rest
endpoint. The consumer continues applying the stop and switches to Hold only
after applying that same owner's stopped command, retaining its exact rest
reference. A stale timer cannot stop a successor. Neither an action's nominal
result nor a measured pose may replace the moving command at timeout. Failure
to complete the stop is explicit; it must not silently retain moving control
forever or claim successful rest. This exchange does not change the tree's
timeout or reinterpret non-sustain HBO duration as an independent stop request.
Stop admission uses the configured maneuver-start timeout. After an applied
stopping sample, the completion failure deadline uses the existing maximum
certified stop duration plus producer publication and stream-freshness budgets.
Successful applied rest ends the wait immediately; retries cannot extend it.
Local Hold continues to consume and acknowledge that exact owner's stopped
stream while emitting its fixed rest command. This retains fresh command
ownership for a delayed successor; it does not resume object tracking. A client
control reset fences that retained binding, and an evidenced PX4 native-Hold
takeover retires it under the existing navigation epoch/transition rules.
Local offboard Hold and PX4 native Hold are different authority states. A
historical STOPPED acknowledgement alone is not durable authority after local
reference control changes. Supported positional successors use the existing
fresh applied-rest and finite-start path and retire the old session on takeover;
unsupported successors fail explicitly without substituting a measured seed.
Paused or prepared cached samples retain those states even if a stop was
requested; they cannot advertise active stop progress.
Before the subsequent CableLanding handover, the session finishes an owned
bounded stop and requires an applied rest command. Line PID receives the stopped
pose anchor before taking ownership through its existing mixed position/velocity
channels. The first landing command remains subject to the ordinary reference
guard.

`minimum_target_altitude` remains a target constraint, including the current
ground-altitude estimate. A session starting below that target level may still
recover upward. The new command safeguard uses the lower of the initial seed
altitude and initial target minimum as its fixed floor. Before accepting each
new command, the session checks that command and the complete bounded stop from
its position, velocity and acceleration against the floor. It retains the
previous accepted stop until the new command passes. A loss of tracking input,
an estimator reset, exhausted authority or cancellation must preserve command
ownership through the committed stop rather than substitute measured pose or
release a moving command. An infeasible initial seed is an explicit failure.

The 0.4 m offset cap is not a conductor-clearance policy. FlyToObject and
HoverByObject have no separate full-path cable-clearance rule; the nominal
TargetProvider stand-off and HoverByObject's maximum target-tracking distance
must not be misrepresented as one. These checks bound emitted command points
and the committed stop curve. They do not establish physical clearance under
localization uncertainty or certify unconsumed portions of every planned curve.

## Mission Exit

An operator ends a mission by switching PX4 out of the mission-owned mode
(Hold, Position, any other mode); there is no separate stop command. That is a
**Mission Exit** (see `CONTEXT.md`): one authoritative transition in the Mission
layer, run once per mission run, instead of each component discovering the loss
of control on its own.

Trigger: the Mission mode executor loses PX4 command authority for anything the
mission did not initiate, i.e. `vehicle_status.executor_in_charge` stops naming
the executor while a run is active (operator mode change, PX4 failsafe), or
stick input makes the executor hand over to Position mode. Mission-driven
transitions (next-mode handoffs, the executor's own land/takeoff/arm/disarm and
the mission-done mode) keep the executor in charge and never count. Two
observers race to latch it and the first wins: a dedicated vehicle-status
monitor in an independent callback group (not delayed by px4_ros2's
synchronous commands; it needs an in-charge sample received after the run
began, then a newer not-in-charge sample) and px4_ros2's
`onDeactivate(reason)`. A `Deactivated` completion of the scheduled mode is
deferred until px4_ros2 has finished that callback, so a Mission Exit is never
mistaken for a mode failure and the executor never schedules the mission-done
mode over the operator's choice.

Ordered cleanup:

1. Latch the exit (reason, PX4 nav state) and close the Mission dispatch gate.
   Maneuver, mode-executor, gripper and PL mapper nodes hold a shared dispatch
   permit for their whole dispatching tick; closing takes it exclusively, so a
   tick that is already sending completes first and nothing is sent afterwards.
   Under that permit, immediately before sending, each tick also consults the
   freshest `vehicle_status` of the Mission process (the monitor runs on its own
   executor thread): if it already shows the executor out of charge, the tick
   withholds the goal and runs the Mission Exit itself.
2. Stop setpoint consumption of every mission mode and suppress stale
   tree-completion reports.
3. Stop every running tree (non-blocking); tree teardown halts running goals.
4. Complete a pending `ModeExecutorAction` goal (its server rejects cancel).
5. Release reference control in the Mission `ManeuverReferenceClient` and send
   Core `release_consumer_control` for this process' request identities
   (`producer_epoch`, counter `<= last_request_counter`). Core then clears that
   scope's queued goals, ends an executing goal with `CONSUMER_RELEASED`
   (canceled if a cancel was requested, else aborted) without controlled-stop
   ACK waits, ends a late goal of the scope before it executes, and retires a
   completed retained owner (terminal hold, object session, retained callback)
   of the scope. A terminal hold whose owner is in the scope is retired even
   when the callback binding names a later request that was started from it,
   or when that binding is already gone; only a live callback of a request
   outside the scope keeps it (field 2026-12-08 15:14: the hold of a
   same-target Hover outlived the Mission Exit of the yaw alignment started
   from it and rejected every in-air re-activation). Goal admission is unchanged: a goal that cannot register is
   rejected in every PX4 state. The scope is sticky, so an owner left behind
   by an in-scope goal that ends later is retired on the next scheduler tick.
   Later runs mint larger counters and are unaffected.
6. Stop mission-started side effects: the PL mapper gets the Leave Cable stop
   (`STOP`, reset) if the mission left it started, paused or frozen. The gripper
   is never actuated by an exit.
7. Executor bookkeeping (inactive, global blackboard cleared) and
   `/mission/status`: `mission_active=false` with `exit_reason`,
   `exit_px4_nav_state`, `exit_stamp`.

An operator exit logs INFO only; a failsafe exit logs ERROR. Everything stays
fail-closed: no goal of an exited run can execute. A stale activation of a
mission mode processed after the exit is refused; the next run (executor
activation) or a standalone mode start reopens dispatch.

The handover is the client's job: Core keeps its admission semantics and log
levels. Core only reclassifies maneuvers that are already running when it sees
PX4's native state before Mission reacts: a fresh PX4-native navigation state
without `vehicle_status.failsafe` is operator native control, so "not in
offboard mode" from a running maneuver and the resulting "Maneuver failed" are
INFO. Failsafe, stale or missing navigation evidence keeps WARN. A goal whose
send raced the exit and is rejected by Core while the exit is latched is ended
quietly (INFO) by the Mission node; the forked `RosActionNode` still logs its
own "Goal was rejected by server" line for that residual race.

Every `release_consumer_control` request carries its real cause and the PX4
navigation state it concerns; Core treats them all alike and only names them in
its log (`<kind>: consumer <epoch> released control up to request <n> (<cause>;
PX4 nav_state <n> = <mode>)`, the retirement lines and the
`consumer released (<kind>)` maneuver endings) and in the
`consumer_control_released` trace:

| Reason | Kind in Core's log | Sent by | `px4_nav_state` |
|---|---|---|---|
| `REASON_OPERATOR_MODE_CHANGE`, `REASON_OPERATOR_STICK_OVERRIDE`, `REASON_FAILSAFE`, `REASON_CABLE_LATCH_LOST` | Mission Exit | the mission executor's Mission Exit | the state PX4 switched to, or `unknown` |
| `REASON_FRESH_RUN` | New run | a new mission run, a standalone mode start, a Custom Operation activation | `NAV_STATE_UNKNOWN` |
| `REASON_MODE_DEACTIVATED` | Mode deactivated | a Custom Operation deactivation (PX4 left its mode, for any reason) | the state PX4 switched to, or `unknown` when the Custom Operation had not seen it yet |
| `REASON_PX4_HANDOFF` | Handoff to PX4 | the mission's Land handoff | 18 (Land) |

`NAV_STATE_UNKNOWN` (255) is logged as `unknown`; 0 is PX4's Manual mode, never
a placeholder. Before 2026-12-12 a Custom Operation ended by the operator's Hold
was logged as `Mission Exit ... (operator mode change, PX4 nav_state 0)`, and
the Land handoff and a cable-latch-loss exit as `New run`.

## Pre-Execution Ends

A goal can end before its server executes it: while it is queued, while the
scheduler prepares its start (for example while a predecessor's terminal hold
quiesces), while it waits for its server's previous execution to return, or
while it waits for the reference callback token. Its worker then ends the ROS
goal, marks the scheduler's request terminated (a never-executed request keeps
the retained hold it was started from, see above) and frees the server's lock
and token request, so the next goal of that server executes. One line names
the cause:

| Cause | Result | Level |
|---|---|---|
| The client canceled (a behavior-tree halt on a recharge decision or a mode change, a newer goal) | CANCELED | INFO `request <id> was canceled by its client before it started` |
| A consumer release (Mission Exit, new run, mode deactivated, PX4 handoff) | CANCELED if a cancel was requested, else ABORTED | INFO `Consumer released (<kind>) ...` / `consumer released (<kind>) while request <id> waited for ...` |
| The scheduler dropped it without either (a queue clear, a failed predecessor) | ABORTED | WARN `request <id> was removed from the scheduler ...` |
| The maneuver server stopped | ABORTED | WARN |

The client's cancel decides before the queue check: a canceled goal the
scheduler also dropped still ends CANCELED at INFO. The ROS transition itself
(`finalizeGoalSafely`) is DEBUG; it warns only when a cancel was requested but
the goal no longer reports canceling (the client then receives ABORTED). A goal
canceled after the scheduler executed it is not a pre-execution end: it waits
for its server and token and takes the executing cancel path. SIM soak S004
(2026-12-12) is the reference case: a battery-low recharge halted Inspection
Demo's waypoint path 0.45 s after it was accepted, while the scheduler quiesced
the yaw alignment's hold; the outcome was correct but was logged as two WARN
lines.

## Refusal and Failure Reason Codes

Every refusal and failure of a maneuver goal carries a stable,
machine-readable reason code next to its operator-readable message. Clients
decide on the code, never on the message: the message's wording changes with
the code that produces it. Until 2026-12-13 the SIM harness chose its
straight fallback by matching Core's target-refusal wording; Core reworded it
(superproject 3aa49fd) and W7 5.7d broke silently for a day (N90, N92).

The one definition is `iii_drone_interfaces/msg/ManeuverReasonCode.msg`
(constants, `VERSION`); `iii_drone_contracts.maneuver_reasons` is its ROS-free
mirror, and a Contracts test keeps the two equal. `VERSION` increases when a
code is added; a code is never renamed, reused or removed. A client that
receives a code it does not know treats it as `MANEUVER_FAILED` (or, refused
at admission, `GOAL_REFUSED`) and shows the message. An empty code means
none: a success, or a result from a head older than version 1.

Where the code travels:

| Carrier | Field | Notes |
|---|---|---|
| Every maneuver action result | `reason_code`, `reason` | empty on success; set on every failure, cancellation and pre-execution end |
| `/control/maneuver_controller/goal_rejections` (`ManeuverGoalRejection`) | `reason_code`, `admission` | admission true: the goal was refused (no result follows); false: an accepted goal failed (its result follows with the same code) |
| `CustomOperation` result | `error_code`, `goal_refused` | the underlying maneuver's code, or the operation's own (`CANCELLED`, `REFERENCE_OWNERSHIP_LOST`, `NOT_IN_CONTROL`, `INVALID_PARAMETERS`, ...) |
| Runtime API operation result (`/operations/status`, the `result` operation event) | `error_code`, `goal_refused` | `iii_drone_contracts.CustomOperationResult` |
| MCP operation goal records | `error_code`, `goal_refused` | `operation.goal_status` and the deploy workflow's step records |
| Consumer fault (`ManeuverReferenceAck` with `STATUS_PAUSING`, `PauseReferenceStream`) | `reason_code` | `CONTINUITY_REJECT` or `REFERENCE_LOSS`; Core gives it to the maneuver it must abort |
| Trajectory generator (`ComputeReferenceTrajectory` response) | `reason_code` | `PLANNING_TIME_LIMIT`, `PLANNER_NO_PATH`, `PLANNER_FAILED` |

The codes (version 1):

| Code | Raised by | When |
|---|---|---|
| `GOAL_REFUSED` | admission | a refusal with no more specific code |
| `INVALID_PARAMETERS` | admission, Custom Operation | wrong maneuver type, invalid tolerance, duration, velocity, frame, request identity; unparsable operation arguments |
| `VEHICLE_NOT_READY` | admission, execution | not armed, not in flight, no valid position, PX4 odometry incomplete, not on the target cable; disarmed or no longer flight-capable mid-maneuver |
| `NOT_IN_CONTROL` | admission, execution, Custom Operation | PX4 not in the offboard / external mode, an operator's PX4-native mode, the Custom Operation deactivated or taken over by the sticks |
| `GRIPPER_NOT_READY` | admission, Custom Operation | the gripper is not armed for a landing, or its release is not confirmed for a take-off |
| `TARGET_INVALID` | admission | no target, wrong target type, target transform unavailable, outside the allowed geometry (alignment, distance, stand-off, frame) |
| `TARGET_TOO_CLOSE_TO_CONDUCTOR` | admission (`cable_aware_fly_to_position`) | the cable-aware target rule (section "Cable-Aware Planner Clearance") |
| `NO_POWERLINE_OVERVIEW` | admission (`cable_aware_fly_to_position`) | no stored powerline overview |
| `STRAIGHT_PATH_CONDUCTOR_GUARD` | admission (`fly_to_position`, a waypoint path's entry leg) | the straight-path conductor guard |
| `BELOW_MINIMUM_ALTITUDE` | admission | a target or waypoint below `minimum_target_altitude` above the ground estimate |
| `SERVER_UNAVAILABLE` | admission, Custom Operation | the server or controller is not running, not started or marked unavailable; no server answered |
| `MANEUVER_BUSY` | pre-execution, Custom Operation | the reference callback token or binding could not be taken; another operation owns admission |
| `PLANNING_TIME_LIMIT` | execution (cable-aware) | the planner ran past `cable_aware_planning_time_limit_s` |
| `PLANNER_NO_PATH` | execution (cable-aware) | A* and every detour found no cable-safe path |
| `PLANNER_FAILED` | execution | any other planner or interpolation failure, or no answer within the limit and its allowance |
| `TRANSIT_FOLLOWING_ERROR` | execution | the in-transit following-error guard tripped |
| `TERMINAL_CLEARANCE_EXHAUSTED` | execution | the terminal hold's measured clearance is exhausted, or shrank below the active correction path |
| `TERMINAL_TRACKING_FAILED` | execution | any other terminal-hold failure (authority exhausted, no convergence, stale or discontinuous odometry, an estimator reset) |
| `OBJECT_TRACKING_FAILED` | execution | a FlyToObject / HoverByObject tracking session failed |
| `CONTINUITY_REJECT` | execution (consumer) | the consumer rejected a reference outside its continuity envelope and the maneuver could not be rebased |
| `REFERENCE_LOSS` | execution (consumer), Custom Operation | the consumer lost the reference (delivery deadline, invalid reference) and the maneuver could not be rebased |
| `CONSUMER_RELEASED` | pre-execution, execution | a consumer release (Mission Exit, new run, mode deactivated, PX4 handoff) |
| `CANCELLED` | pre-execution, execution, Custom Operation | the client cancelled |
| `MANEUVER_REMOVED` | pre-execution, execution | the scheduler dropped the goal (a queue clear, a failed predecessor, a stopped server) |
| `REFERENCE_OWNERSHIP_LOST` | Custom Operation | the operation could not keep or hand over reference ownership |
| `MANEUVER_FAILED` | execution, Custom Operation | a failure with no more specific code |

Inside Core, goal admission notes each refusal with its code
(`NoteGoalRejectionReason(code, ...)`, the first one is kept); an execution
notes its first failure (`ManeuverServer::noteFailure`), and the worker maps
its terminal outcome to the result's code (`TerminalReasonNote`). The planner
throws `CodedFailure`, whose code survives the plan summary appended to its
message. The Custom Operation takes the result's own code and message;
against a head without codes it falls back to the failure published on
`goal_rejections`, then to `MANEUVER_FAILED`.

**In the flight record.** Each line that logs a refusal or failure carries the
code as one `reason_code=<CODE>` (in brackets), so the record is greppable by
code: Core's `<maneuver> goal rejected [reason_code=...]`, `failed after <t> s
[reason_code=...]`, `cancelled after`, `ended after`, the pre-execution lines,
the following-error ERROR line, `terminal tracking failed [reason_code=...]`,
the trajectory generator's `Trajectory computation failed [reason_code=...]`;
the consumer's `beginReferenceLossStop() [reason_code=...]`; the Custom
Operation's `failed after` / `cancelled after` / `operation refused` /
`operation aborted` lines; the behavior-tree node's `Maneuver action aborted
[reason_code=...]` and `Maneuver action failed [reason_code=...]`; the Runtime
API's `Custom operation <op> failed after ... [reason_code=...]` journal line.
The code is also in the `maneuver_server_execution_result` trace event and the
behavior tree's `bt_action_result` / `bt_action_failure` events
(`result_reason_code`). The codes mean the same on every profile; on `real`,
`opti_track` and `hil` (INFO logging) every one of these lines is INFO or
above.

## Failure Semantics

- A failed current maneuver terminates current execution and clears queued
  successors.
- A failed retained hover reference callback only clears queued successors when
  the current maneuver is an active hover maneuver. If the current maneuver is
  already terminated or is a successor, the callback is stale and must be
  ignored.
- A dead maneuver action server is a mission failure, not a mission executor
  process failure.
- Scenario tooling must treat critical node nonzero exits, PX4 failsafe, and
  unexpected landing before cleanup as failed safety verdicts.
