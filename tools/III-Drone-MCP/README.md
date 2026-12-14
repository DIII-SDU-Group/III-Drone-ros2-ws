# III-Drone MCP

Workspace-level MCP stdio server for agent-operated III-Drone workflows.

The server exposes operations for:

- CustomOperation maneuver actions through `iii_drone_mission.operations_client`.
- Mission executor requests and payload/perception services.
- Configuration inspection and updates.
- PX4/Gazebo/QGroundControl simulation tool lifecycle control.
- PX4/QGroundControl-equivalent MAVSDK/MAVLink commands and PX4 external nav-state activation.
- Resettable PX4 SITL battery state through `battery.reset`, without restarting the simulation stack.
- ROS topic listing, endpoint inspection, and timed/message-count capture artifacts.
- Gazebo inspection helpers, GUI camera pose control, and PNG image snapshots.

## Runtime and profile

The server runs in the devcontainer and acts on that runtime: the CLI children
it starts are the workspace CLI there (no native install, so no SSH route),
and the Runtime API is `III_RUNTIME_API_URL`, else `127.0.0.1:8765`. No tool
takes a runtime target or profile; the profile is the one the runtime reports
on `/identity` (on a Pi, the one `iii host provision --profile` provisioned).
The ground computer's stored host (`iii host set`) belongs to the native `iii`
on the host and does not apply here.

## Who asked: the flight record names the tool call

Every tool call that can change the system or the vehicle (all but status,
observation, logs, flight data and the goal registry; `iii_drone_mcp.attribution`)
gets a call id (`mcp-<hex>`) and is named to the system daemon, which logs it
and writes `system_request` (`started`) and `system_request_result`
(`succeeded`, `failed`) into the open flight with the tool, its arguments and
this server's process. The CLI commands the call runs and its Runtime API
requests carry the same tool and call id, so the daemon's and the Runtime
API's lines join on it ([Flight data](../../docs/flight-data.md), "Requests").
A daemon that does not run is skipped; recording never fails a tool.

## Waits on the vehicle's progress

A wait that judges PX4, the vehicle or the simulated world (a take-off, a
pose and its settle time, a mode, a stable PX4 health report, arm/disarm,
take-off and land postconditions, powerline detection, the simulated
battery, the SIM observation tools) measures its timeout in the vehicle's
time (`iii_drone_mcp/vehicle_time.py`): simulation time read from `/clock`
when the Runtime API proves a `sim` or `hil` runtime and `/clock` is live,
the monotonic clock otherwise, so a real aircraft is unchanged. A Gazebo
slower than real time therefore stretches these waits instead of failing
them; a stopped simulation still ends a wait after 10x its timeout of wall
time. Waits on I/O and processes (a message, a service, a publisher match,
the daemon) stay on the monotonic clock.

## Gripper and disarm safety

A perched aircraft hangs disarmed under a power line held only by the
magnetic charger gripper. The MCP (`iii_drone_mcp/vehicle_safety.py`) keeps to
two rules: the gripper opens only through the charger/gripper node's OPEN gate,
and a real aircraft is never disarmed with the gripper open or forced to
disarm.

- `payload.gripper` calls the node's `GripperCommand` service. The node
  refuses `open` unless the board reports open or PX4 reports the aircraft
  armed and airborne with upward thrust. The result names the response
  (`response_name`: `SUCCESS`, `REFUSED`, `ERROR`, ...), the node's `message`
  (why it refused) and its commanded state (`gripper_commanded`) when
  published. There is no bench override in the MCP: that is `iii payload
  gripper open --bench`, interactive at a terminal only, and the CLI refuses it
  for an agent tool (`III_AGENT_TOOL`, set for every CLI child the MCP runs;
  those children also get no stdin). The MCP never sets the service's
  `operator_override`: that is the GUI's Open and Close alone.
- `mission.executor_action` with `force_disarm` and `px4` `disarm_direct`
  with `force` are refused unless the runtime is provably simulated: the
  Runtime API's public `/identity` (`III_RUNTIME_API_URL`, else
  `127.0.0.1:8765`) reports profile `sim` or `hil` and `III_SYSTEM_PROFILE`,
  when set, does not disagree. The devcontainer sources the dev environment
  even when its ROS graph reaches a real aircraft, so the environment alone
  never proves a simulation; an unreadable identity counts as a real aircraft.
- `px4` `arm_direct` with `force` (it skips PX4's preflight checks and III's
  arming gate) and `px4` `set_param` are refused the same way unless the
  runtime is provably simulated: a real aircraft's PX4 parameters change only
  through `iii px4 param-baseline --profile <profile>`.
- Outside `sim`/`hil`, `px4` `disarm` and `disarm_direct` are refused while
  Core's combined drone awareness reports the aircraft on the cable without a
  latched gripper, reports its location unknown, or is not received.
- `mission.select_catalog_entry` selects through the Runtime API
  (`POST /cli/commands`, `mission.catalog.select`): the Runtime API's
  maintenance gate decides, and the mission executor below it holds arming
  while it applies the selection and refuses an armed or flying aircraft. It
  never calls the executor's raw `select_mission_catalog_entry` service.
- `mission.set_bool_service` refuses every service of the charger/gripper
  node (`/payload/charger_gripper/...`).

Seeded simulation geometry and test poses live in:

```bash
tools/III-Drone-MCP/config/hca_full_pylon_setup_geometry.json
```

This fixture includes ground-truth powerline reference geometry, named drone
positions, perception visibility expectations, mission staging poses, and
Gazebo snapshot camera poses for the `hca_full_pylon_setup` world.

Run from a sourced III-Drone/ROS environment:

```bash
tools/III-Drone-MCP/bin/iii_drone_mcp_server
```

When invoked as root in the devcontainer, the server re-execs as the `iii`
runtime user by default so ROS 2, Gazebo, and PX4 tooling share the same user
context as the supervised system. Set `III_DRONE_MCP_ALLOW_ROOT=1` to disable
that behavior.

Container discovery returns a `docker exec -u iii ...` prefix for the same
reason. Do not use a root `docker exec` prefix for workspace commands that can
write `build/`, `install/`, `log/`, runtime state, or configuration artifacts.

For editable installation into the current Python environment:

```bash
python3 -m pip install -e tools/III-Drone-MCP
iii-drone-mcp-server
```

Temporary artifacts default to `/tmp/iii_drone/...` so MCP runs do not pollute
the workspace. Override with `III_DRONE_MCP_ARTIFACT_DIR`,
`III_DRONE_MCP_OBSERVATION_TEST_ARTIFACT_ROOT`, or explicit `--artifact-dir` /
`--artifact-root` arguments when artifacts should be retained elsewhere.

## Mission Deploy Workflow

The staging sequence for reach-cable mission runs can be launched as one
workflow:

```bash
iii-drone-mcp-mission-deploy \
  --artifact-dir /tmp/iii_drone/mission_deploy/manual \
  --position-id mid_corridor_taken_off_conductors_visible
```

It first checks the stored powerline overview. If a valid overview is already
stored, it skips staging/perception, takes off if PX4 is not already in flight,
then activates the mission mode. If no valid overview is stored, it takes off if
needed, activates CustomOperation, flies to the staging pose, waits until the
`world -> drone` pose is physically near that target, starts the PL mapper,
waits for the configured number of published powerline lines, stores the
powerline overview, then activates the mission mode.

With `--require-pylon-overview` it then surveys the pylons: cable-aware to the
over-corridor position, straight to the two pylon positions and back over the
corridor. The way down to the staging pose is two legs: cable-aware to
`--pylon-return-waypoint-id` (default `low_entry_side`, low on the corridor
side and outside the cable clearance), then the short straight leg in to the
staging pose. A straight line from over the corridor passes the top conductor
(about 0.4 m in SIM), and Core's straight-path conductor guard
(`straight_path_min_cable_distance_m`) refuses it; the staging pose is inside
the cable clearance, so a cable-aware flight cannot end there either.

A target that the cable-aware clearance precheck refuses because it lies inside
the clearance on purpose (the staging pose under the conductors) is flown
straight only when Core's straight-path conductor guard admits the leg: it may
not pass a stored conductor closer than `straight_path_min_cable_distance_m`
(1.0 m), or than its nearer end when an end is already nearer.
`validate_direct_path_clearance` applies that rule, with the guard distance read
at use, before the goal is sent (and refuses without a stored overview, which
Core would skip); Core checks the leg again at goal admission. Until 2026-12-12
the workflow refused any leg that came nearer to a conductor than its ends,
however far away (a leg 3.2 m from every conductor). A refused or failed leg
fails its step with the Custom Operation's error and Core's stable reason code,
for example `failed [reason_code=STRAIGHT_PATH_CONDUCTOR_GUARD]: fly_to_position
rejected: ...`, never with a bare `failed`.

A cable-aware leg that fails is retried (`--cable-aware-fly-attempts`) unless a
retry cannot change the outcome. That is decided on Core's reason code (the
goal's `error_code`), never on the message: `PLANNING_TIME_LIMIT`,
`PLANNER_NO_PATH`, `PLANNER_FAILED` (the planner plans the same geometry
again), `TARGET_TOO_CLOSE_TO_CONDUCTOR` and `NO_POWERLINE_OVERVIEW`, or the
workflow's own overview or target-clearance precheck refused. Until
2026-12-13 this matched Core's wording (`"a* failed"`, `"trajectory generation
failed"`, ...), which a reworded Core message would have broken silently (N92).
The codes: [maneuver action lifecycle contract](../../docs/maneuver-action-lifecycle-contract.md),
section "Refusal and Failure Reason Codes".

The staging pose (`mid_corridor_taken_off_conductors_visible`) is about 1.9 m
below SIM's lowest conductor, inside the 2.1 m the cable-aware precheck requires
(2.0 m clearance + 0.1 m arrival tolerance + 1 mm). With a stored overview the
first staging leg is therefore refused cable-aware and flown straight from the
take-off hover, which passes about 1.35 m from that conductor and which the 1.0 m
guard admits; without one it is a plain FlyToPosition. The refusal step records
the rule and the distances (`nearest line distance 1.8872 m < required 2.1010 m
(clearance 2.000 m + arrival tolerance 0.100 m + 1 mm terminal-hold margin)`),
and the straight-leg check its closest approach, allowed distance and both end
distances. `test/test_staging_plan_geometry.py` pins this plan against the SIM
fixture.

The workflow is SIM and HIL only: it maps the `hca_full_pylon_setup` fixtures
through Gazebo ground truth and checks every cable-aware leg's overview against
the SIM conductors, so on `real` and `opti_track` it fails at its first fixture
mapping (and a cable-aware leg to an explicit `--x/--y/--z` pose at the SIM
overview check). There the overview is captured from the GUI's Perception page. With the
2026-12-08 line the lowest conductor is 18.6 m above the take-off ground, so a
capture pose under the line at hover height is about 17 m from every conductor,
far outside the real profile's 2.7 m (2.5 m clearance + 0.2 m arrival tolerance
+ 1 mm); neither precheck constrains it.

A fly leg ends on the Custom Operation's result, nothing else: the wait spins
for the result (`operation.goal_status` and the tools' `spin_operation_goal`)
and takes it the moment it arrives. Until 2026-12-12 the wait also probed the
maneuver queue and the Gazebo pose and, when both said arrived, cancelled the
goal and called the leg done. The result arrived inside that probe (10-230 ms
after the Custom Operation sent it), the wait went on with its older poll, and
in 5 of 35 SIM legs it spent the 4-5 s of a Gazebo pose query before
cancelling a goal that had already succeeded (N86).

Every fly leg's wait ends on one of two separate limits when no result comes:

- feedback staleness: no goal feedback for `--fly-feedback-stale-timeout-sec`
  (10 s), counted since the last feedback or, before the first, since the goal
  was accepted. Core publishes feedback about every 0.1 s while a maneuver runs,
  so a stale stream means the maneuver controller or the Custom Operation
  stopped. The failure names both entities' states (`iii system status`) and
  the vehicle's distance to the target, for example
  `goal feedback stale: no feedback for 10.1 s (limit 10.0 s; 1210 received before); maneuver_controller inactive, custom_operation inactive; vehicle 1.30 m from the target`;
- the leg budget, in vehicle time (simulation time in SIM and HIL):
  `--fly-leg-budget-factor` (3) times the duration Core plans for the leg, plus
  `--fly-leg-budget-allowance-sec` (60 s). The planned duration follows Core's
  interpolator from the straight distance and the configured
  `/control/trajectory_interpolator/interpolation_*` limits, read at the start
  of each leg; a cable-aware leg's distance is scaled by
  `--cable-aware-path-length-factor` (2) for its A* detour. The 34.8 m pylon_2
  leg plans 145 s in SIM (0.45 m/s) and gets 495 s; on `real` (2.1 m/s) it plans
  31 s and gets 153 s. A fixed `--fly-wait-timeout-sec` replaces the derived
  budget; `--fly-leg-budget-factor 0` disables it.

Every limit fails only a leg that has stopped (no feedback) or has run for three
times its planned duration plus a minute, so a long, healthy leg on a slow host
never reaches them.

The same sequence is exposed through MCP as nonblocking tools:

- `workflow.start_mission_deploy`
- `workflow.mission_deploy_status`
- `workflow.cancel_mission_deploy`

`workflow.start_mission_deploy` returns immediately with a `workflow_id`, PID,
status path, and log path. Progress is written under `/tmp/iii_drone` and can be
queried while the workflow is running.

## Operation Goal Handles

Nonblocking `operation.start*` tools return an MCP-side `goal_id`. That handle
is process-local: it is valid only while the MCP server or `mcp_batch` process
that created it is still alive. Responses include `mcp_session_id` and
`goal_registry_started_at` so operators can tell which process owns a handle.

If a process exits, active process-local goals are cancelled during shutdown.
If an old `goal_id` is queried from a new process, goal tools return
`unknown_goal_id` with `goal_not_recoverable=true`. Use
`operation.goal_registry_status` to inspect the current process registry and
`operation.discover_active_goals` to report the relevant ROS action surfaces.
ROS action status topics do not expose enough typed operation metadata to
reconstruct lost MCP goal records after restart.

Nonblocking operation goal payloads use a stable schema across start, status,
feedback, result, wait, cancel, and list tools. Important fields are:
`goal_id`, `mcp_session_id`, `ros_goal_id`, `action_name`, `accepted`, `state`,
`started_at`, `accepted_at`, `completed_at`, `cancel_requested_at`,
`cancelled_at`, `failed_at`, `feedback_count`, `last_feedback`,
`last_feedback_at`, `result`, `error`, `error_code`, `goal_refused`,
`target_summary`, `reference_frame`, and `suggested_next_tools`. `error_code` is
Core's stable reason code of a failed or cancelled goal (the Custom Operation
result's `error_code`, `ManeuverReasonCode`; null from a head without codes),
and `goal_refused` is true when Core refused the underlying goal at admission.
Decide on the code, never on `error`'s wording.

Object targets (`operation.fly_to_object`, `operation.hover_by_object`):
`target` is `{target_id, target_type, reference_frame_id, target_transform}`.
`target_type` defaults to 1 (a cable). `reference_frame_id` defaults to
`drone`, as the mission trees use it; only the drone frame or a frame fixed to
it (e.g. `cable_gripper`) is accepted, and `world` is refused here, by the
Mission node and by Core. `target_transform` is the object relative to the
drone at the target, e.g. `{"translation": {"z": 1.5}}` for 1.5 m below the
cable; Core refuses a stand-off under
`/control/maneuver_controller/object_min_standoff_m` (0.5 m: a missing
transform is zero, the aircraft on the object). See
[object targets](../../docs/core-control-perception.md#object-targets-and-their-reference-frame).

Valid `state` values are `active`, `succeeded`, `failed`,
`cancel_requested`, `cancelled`, `rejected`, and `unknown`. Rejected and unknown
responses still include the schema fields with null or empty values where no
goal was accepted.

`operation.start*` uses only action-server and goal-acceptance timeouts
(`send_timeout_sec`). It does not wait for maneuver execution. Use
`operation.wait_goal` when a blocking wait is explicitly desired. By default
`operation.wait_goal` waits until the action reaches a terminal state; add
`no_feedback_timeout_sec` with `allow_no_feedback=false` to diagnose stale
actions, or `max_wait_sec` only when the caller intentionally wants a bounded
wait. Observation tools such as `sim.observe_window` use observation duration
only and do not cancel actions.

## Blocking Semantics

Use nonblocking `operation.start*` tools for operational workflows that need
concurrent observation. Legacy/simple `operation.fly_to_position`,
`operation.hover`, and other direct `operation.*` action tools block until the
underlying action result. `mission.executor_action` blocks until the mission
executor action result. Service-backed tools block until the service returns.
PX4 tools block until command acknowledgement/postcondition where applicable.
Simulation and system tools block until lifecycle/readiness checks complete.
`mcp_batch` executes calls sequentially; concurrency comes from starting a
nonblocking operation, then running observation/status/snapshot calls while the
operation goal remains active in the same batch process.
