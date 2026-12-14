# Flight record diagnosability audit, 2026-12-12

Question: is one flight's record (`flight-data/<profile>/<date>/<flight>/`:
logs, bag, timeline, parameters, software, resources, ULog) complete enough to
find the root cause of any issue that arose in that flight, on the `real` and
`opti_track` profiles, without SIM ground truth, a re-run, DEBUG output, a live
process inspection or knowledge outside the record?

User rule (2026-12-12): a flight-data batch must be fully complete to identify
any issue that arose during the flight. The test objects are SIM records of
the 2026-12-11/12 weekend (W7 and the SIM soak); the verdict is about what a
record of the same flight on `real` would contain.

Short answer: before this change, 5 of the 11 weekend findings were fully
derivable from a `real` record alone, 4 partly and 2 not. The gaps were the
aircraft's log level (INFO; SIM investigations leaned on DEBUG lines), how
the processes were started (environment, command lines), the outcome of a
Custom Operation, the cause of a mission's end, PX4's mode changes in the
timeline, the `opti_track` topic list, the journal's last seconds before a
power loss and the producer's side of a reference continuity rejection. This
change closes them; one gap needs N77's change (a vehicle that stops
following its reference), and four smaller ones are listed as open.

## 1. Evidence used

- W7 6.4 flight `2026-12-11_23-30-47Z` (`/mnt/vol/iii-infra/evidence/w7-wk8-6.4/`).
- SIM soak items S001-S009 (`/mnt/vol/iii-infra/soak/evidence/`), among them
  the S006 snag flight `2026-12-12_08-40-45Z` (closed copy), and the 60 newest
  closed int3 flights (logs only, copied to `/mnt/vol/iii-infra/n78/int3/`).
- The int2 lock-race flights `2026-12-11_19-19-41Z` and `19-22-06Z`.
- The agents' analyses: N67 (6.4 and the int2 driver CPU), N69 (S001/S003),
  N70 (S002), N72 (S004), N73 (S005), N74 (S006-S008), N75 (S009), N60 (the
  lock race), N71 (daemon setup drift): their evidence folders and, for what
  they ran, their session transcripts.
- Real records on the laptop: 26 `real` flights of 2026-12-08 and the
  `opti_track` flights of 12-02 to 12-07. They predate the parameter,
  resource, software and process-log parts of the record, so they show what an
  older daemon left, not what a current `real` flight records. Two facts come
  from them: on the Pi every node logs at INFO (0 DEBUG lines in the 14
  maneuver controller logs of 12-08, against 2,108 in the 2-minute SIM flight
  of S006), and the PX4-to-wall-clock
  offset in a bag is stable to 7.6 ms (section 4.4).

## 2. Replay of the weekend's findings

"Derivable" means: from this flight's record alone, on `real`, by someone who
has the source at the recorded commit (the record names it) and the docs.
"Time" is the analysis effort the agent spent before naming the root cause,
estimated from its session.

| Finding | What the agent used | Derivable before (real) | What was missing | Now |
|---|---|---|---|---|
| **W7 6.4**: REFERENCE_LOSS_ABORT about 1 s into the hold check, 2 of 3 attempts (N67) | Executor ERROR `reference violates continuity envelope after 0.200 s ... acceleration 0.992/0.950`; controller `REFERENCE_LOSS_ABORT`; bag `/control/maneuver_controller/reference` and `/fmu/in/trajectory_setpoint`; `/control/dt` from `parameters/active.yaml`; Core's 4 m/s³ ramp in the source. About 40 min. | Partly | That the executor compared two references the producer had stamped 0.248 s apart (it skipped one) was rebuilt by matching bag receive times to the executor's 5 Hz tick. | Yes: the ERROR names the producer's gap (`the producer stamped them 0.248 s apart`). |
| **S001, S003**: pl_dir `camera direction unavailable` WARN (N69) | hough's INFO `no lines detected` / `lines detected again after 3.8 s`, pl_dir log, CableLanding's latch lines, bag. Simulation ground truth only to illustrate (the conductor fills 170k of 307k pixels). About 20 min. | Yes | The camera image itself (not recorded on any profile, user decision 2026-11-24); the cause follows from contact time vs detection loss. | Yes (N69 made it an edge-triggered INFO). |
| **S002**: rosbag2 `messages lost on the transport layer: 1` WARN (N70) | Reproduced 30 recordings with the recorder at DEBUG on int1. | No | rosbag2 named the topics only at DEBUG. | Yes (N70: per-topic lines, at-connection losses at INFO). |
| **S004**: `pre-execution cancel` WARNs (N72) | INFO `Battery low 22.57 V below 22.60 V for 2.00 s`, `Recharge starts: reason battery_low`, the BT's `last failed leaf`, the controller's cancel lines. About 15 min. | Yes | Nothing. | Yes (N72: one INFO line with the cause). |
| **S005**: cycle 252 s vs 124 s (N73) | Bag: charger voltage, positions, route lengths; recharge decision lines. | Yes | Nothing (a harness rule). | Yes. |
| **S006**: staging fly-to "not successful (150 s)"; the vehicle hit conductor 4 and hung 47 s (N74) | Gazebo ground truth in the SIM bag (`/simulation/ground_truth/drone/state`, `conductors/geometry`) to see the collision; the controller's INFO; the stored overview. About 90 min. | Partly | (1) No line said the vehicle had stopped following its reference: the fly-to ran 41 s to a target 7.7 m from the stuck vehicle. (2) The Custom Operation's log had only `Dispatching operation 'fly_to_position'.`: no target, no result. (3) Without ground truth, contact must be inferred: the vehicle's track (`/fmu/out/vehicle_odometry`) stopped beside stored conductor 4 (`/mission/powerline_overview_provider/stored_powerline_points`, 1 Hz) while the reference moved on, tilt in the attitude; motor saturation only in the ULog. | Yes once N77's trip line lands (N77, branch `transit-following-error`), with this change's operation outcome line; the ULog must be pulled for the motor outputs. |
| **S007**: `Deferring terminal stop` WARN (N74) | Log order of the stop and the final-rest sample, the source. | Yes | Nothing. | Yes (N74: INFO with its cause). |
| **S008**: `terminal cable clearance shrank` ERROR (N74) | `/control/maneuver_controller/reference_stream` correction at 0.40000000596 m (float32) vs a double tolerance, the source. | Partly | The ERROR named no values. | Yes (N74: `exhausted its correction authority (... m) with the vehicle X m from the target`). |
| **S009**: bag "unreadable" (N75) | Timeline `flight_closed` after the runner's check. | Yes | Nothing (a runner bug). | Yes. |
| **Maneuver lock race**: `Could not acquire lock, aborting goal` on a new run's first FlyToPosition (N60) | In SIM the controller logs at DEBUG: `Accepting and executing goal` at 913.31 in the previous flight, then INFO `Mission Exit ... 1 queued cleared`; the source. About 30 min. | No (on `real`) | The Pi logs the controller at INFO: the goal accepted 25 ms before the Mission Exit, whose worker then held the server's lock for 49 s, had no line. The action status topic in the bag shows a goal UUID, not the request; the ERROR named no holder. | Yes: INFO `fly_to_position goal accepted: request ..., executes now (goal <uuid>)` joins the request, the goal and the action status; N60's fix names what a waiting goal waits for. |
| **int2 driver at 95 % CPU** (N67, N71) | `ps`, `/proc/<pid>/environ` on the live container: a daemon started before the setup change kept `CHARGER_GRIPPER_DEBUG_PORT` (debugpy) and launched the driver without the coarse clock remap. | Partly | `resources.jsonl` showed 86-94 %; nothing in the record said how the driver was started. N71's setup drift was in the daemon status only. | Yes: flight.yaml `runtime` (setup drift, debugger ports, log levels), `processes.jsonl` (each process's command line and environment), `verify` WARN. |

Same root cause class on the aircraft: a Pi's daemon takes its environment
from `/etc/iii/runtime.env` at its start. `iii deploy dev` and `iii host
provision` restart it, so a stale environment is rarer there, but an
environment file edited without a restart, or a node started with an
unexpected command line, now shows in the flight that ran it.

## 3. Coverage on `real` and `opti_track`

`real` records every topic except images (and the SIM depth camera);
`opti_track` records a list. "Before" is the deployment head `72bf287`.

### 3.1 Decisions (reason and deciding values)

| Decision | Where | real | opti_track | Note |
|---|---|---|---|---|
| Arming holds and denials | arming authority log (edge, owner, reason), `/arming_authority/status`, timeline `recording_unhealthy` | Yes | Yes now (status topic added) | |
| Pre-arm gates, operator commands | Runtime API events, timeline `operator_command(_result)` | Yes | Yes | |
| Maneuver goal refused | controller WARN `<maneuver> goal rejected: <reason>`, `/control/maneuver_controller/goal_rejections` | Yes | Yes with N77 (topic) | |
| Maneuver goal accepted | was DEBUG only; action status topic without the request | No | No | Now INFO with request and goal UUID; action status topics added to `opti_track` |
| Maneuver start, end, failure | INFO start (target, yaw), `<maneuver> failed after N s: <reason>` | Yes | Yes | |
| Vehicle stops following its reference (snag) | none | No | No | N77 (guard and its trip line) |
| Reference continuity rejection | executor ERROR with errors and limits | Partly | Partly | Now with the producer's gap |
| Terminal hold, PX4 Hold handover | INFO `Terminal hold: ...`, `Mode deactivated: ...` with PX4 nav_state | Yes | Yes | |
| PX4 mode changes, failsafe | bag `/fmu/out/vehicle_status_v1`; executor INFO handoffs | Partly (bag only) | Partly | Now timeline `px4_mode` with names and failsafe |
| Mission end cause | timeline `mission_ended` without a cause; executor INFO | Partly | Partly | Now `exit_reason`, `px4_mode` |
| Custom Operation outcome | only `Dispatching operation '<name>'.` | No | No | Now the arguments and one outcome line (succeeded / cancelled / failed after N s: error) |
| Latch, hold check, release, retry | CableLanding INFO (latch, hold-check stages with thrust and sink), release reasons (N68) | Yes | n/a (no cable) | |
| Recharge decision | BT INFO with voltage, threshold and duration | Yes | n/a | |
| Stick takeover | executor WARN with stick values | Yes | Yes | |
| Parameter changes | `parameters/updates.jsonl`, timeline, both feed topics | Yes | Yes | |
| Process restarts, recoveries | timeline `node_started`, `recovery_*`, `node_recovered` | Yes | Yes | Now also the restarted process's command line |
| BT leaf failures | WARN per failed leaf, tree end with last failed leaf | Yes | Yes | |

### 3.2 State at rates that reconstruct the dynamics

| State | real | opti_track | Note |
|---|---|---|---|
| Vehicle position, velocity, attitude | `/fmu/out/vehicle_odometry`, `vehicle_local_position` 100 Hz | Same | Attitude rates and accelerations at 100 Hz on `real`; on `opti_track` in the ULog |
| PX4 setpoint actually tracked | `/fmu/out/vehicle_local_position_setpoint` 100 Hz | ULog only | |
| III reference and setpoint | `/control/maneuver_controller/reference`, `reference_stream` (20 Hz while a maneuver runs), `/fmu/in/trajectory_setpoint` (5 Hz executor tick) | reference yes, `reference_stream` with N77 | |
| Battery | `/fmu/out/battery_status`, board voltage | Now `battery_status` | |
| Gripper and charger | every board frame (`board_status`, `gripper_status`, `charger_status`), commanded state, link status | n/a | Resolution is the board's frame rate |
| Perception | mapper lines 6 Hz, direction 4 Hz, Hough angle, radar points 30 Hz | n/a | Camera images not recorded (user decision 2026-11-24) |
| Mission, modes, BT | `/mission/status` 2 Hz, each mode's status 2 Hz, BT INFO | Same | |
| Controller's view of the drone | `combined_drone_awareness` 2 Hz, INFO on location changes | Now recorded | |
| Motor outputs, vibration, EKF innovations | ULog | ULog | The ULog stays on PX4's SD card until `iii flight-data pull`; `verify` warns while it is not here |

### 3.3 Process-level health

| Item | Before | Now |
|---|---|---|
| CPU and RSS per process, host CPU, temperature, throttling | `resources.jsonl` 1 Hz | Same |
| Supervision events | timeline | Same |
| Daemon environment and setup in force | not recorded | flight.yaml `runtime` (setup drift, filtered environment, log levels, debugger ports) |
| Each process's command line and environment | not recorded | `processes.jsonl` at each flight open and 5 s after each start or respawn |
| Software, dirty state | flight.yaml `software` | Same |
| The node log levels in force | not recorded (SIM DEBUG, aircraft INFO) | `runtime.log_levels`, `verify` names the non-default ones |

### 3.4 Time base

All Pi records are on the Pi's wall clock and align to about a millisecond.
PX4's messages carry PX4's boot time in both the bag and the ULog; the bag's
receive time minus `timestamp` gives the offset. Over the 12-08 flight
`15-23-38Z` (`real`, 21,316 samples of `/fmu/out/vehicle_local_position`) the
offset varied by 7.6 ms between its 5th and 95th percentile. On `sim`,
`/rosout` stamps and reference stamps are simulation time while console lines
and bag receive times are wall time. Documented in [Flight data](flight-data.md),
"Time base".

### 3.5 Abnormal ends

| End | Before | Now |
|---|---|---|
| Aborted mission, failed maneuver | logs, timeline | plus the Mission Exit cause, the operation outcome |
| Power loss | bag fsynced every 5 s, reindexed at the next start; timeline fsynced; up to 30 s of journal (kernel under-voltage, USB, the daemon's last lines) never copied | the next daemon start copies the rest of that boot's journal into the cut-off flight (persistent journal, boot id from the cursor) |
| Daemon crash | as above; its traceback stayed in the journal only | copied the same way |
| Recorder restart | `rosbag_2`, `recording_stopped` with error | Same |
| Operator events at a power loss | up to 5 s not copied | Open (section 6) |

## 4. Log volume, budget and lint

- **Volume.** 27 flights of 5-33 min (int3, 12-11/12) logged a median
  65 lines/min at INFO and above, the soak's 26-33-minute mission flights
  62-65/min. Apart from the PX4 link's bursts below, no template exceeded
  2/min; WARN and ERROR were 0-3 per 30-minute flight. A 30-minute `real` flight therefore writes about
  2,000 INFO lines; nothing is buried. The new lines add about one per
  maneuver goal and one per Custom Operation.
- **Budget.** `check_log_budget.py --clean` passed on 58 of 60 int3 flights.
  The two failures were 12-11 flights before the weekend fixes (36 WARN/ERROR
  in a fault run; 565 `User callback queue slow` lines).
- **Gap in the budget.** The PX4 link's journal (`mavsdk_server`) prints
  `[hh:mm:ss|Warn ]` and `[hh:mm:ss|Error]`; the budget counted them as RAW
  lines without a level, so a clean run never flagged them. 6 of the 27
  flights had bursts of `User callback queue slow` (18 to 516 lines; up to
  52/min), the soak flight `2026-12-12_06-21-34Z` 182 of them and two `User
  callback queue overflown` at 06:40:32. No check saw them. The budget now
  classifies them (PX4's acknowledgements of commands III sent over DDS,
  `Received ack for not-existing command`, stay INFO: normal operation). The
  soak's template check uses the same classifier, so such a burst now
  becomes an item.
- **Lint.** `scripts/lint/check_logging.py` is clean on Core, Mission,
  Supervision, Configuration and Runtime.

## 5. Change list (prioritised) and what was done

| # | Change | Status |
|---|---|---|
| 1 | The aircraft log at INFO: put every investigation-relevant fact at INFO. Maneuver goal acceptance at INFO with request and goal UUID (Core `ManeuverServer::handleGoal`); documented in [Logging conventions](logging-conventions.md) | Done |
| 2 | How the processes ran: flight.yaml `runtime`, `boot_id`, `processes.jsonl`; `verify` part `runtime` (Supervision `flight_data/runtime_record.py`, Contracts `check_runtime`) | Done |
| 3 | Custom Operation: arguments and request in the dispatch line, one outcome line per operation (Mission) | Done |
| 4 | Snag: fail a maneuver whose vehicle stops following its reference, with a trip line; reference and vehicle state on every aircraft topic list | N77 (`transit-following-error`) |
| 5 | Timeline `px4_mode` (PX4 mode and failsafe changes with names) and `mission_ended` with the Mission Exit cause (Supervision) | Done |
| 6 | Reference continuity rejection names the producer's gap (Core guard and executor ERROR) | Done |
| 7 | `opti_track` records the low-rate decision and health topics; `recorder.DIAGNOSTIC_TOPICS` with a test for every manifest | Done |
| 8 | The journal tail of a cut-off flight from its own boot (Supervision `journal.copy_tail`) | Done |
| 9 | Log budget classifies `mavsdk_server`'s warnings and errors | Done |
| 10 | Time base documented with the measured PX4 offset | Done |

### Cost on the Pi

- New log lines: one per maneuver goal and one per Custom Operation, a few a
  minute at most; below 0.01 % of a core (the 12-09 audit's 0.2 ms per line).
- `px4_mode`: the daemon's ROS inputs follow `/fmu/out/vehicle_status_v1`
  (2 Hz, best effort) on their existing 5 Hz poll; about 10 timeline lines per
  mission cycle.
- `processes.jsonl` and `runtime`: reading `/proc/<pid>/{cmdline,environ}`
  of 30-60 processes and one `/proc/*/stat` scan at each flight open and 5 s
  after each process start: a few milliseconds each, nothing in between;
  2-10 KB per process snapshot.
- `opti_track` recording: 20-25 more messages/s next to about 400. At the
  12-09 measurement (7.9-10.5 % of a core for 1,300-1,450 messages/s with
  `flight_recorder`) that is about 0.15 % of a core and under 2 KB/s of bag.
- Journal tail: one `journalctl` per unit at a daemon start after a power
  loss or crash.
- `real` records every topic already: no recording change there.

## 6. Verification

- Tests: Supervision (`test_flight_data_runtime_record.py`: environment
  filter, secrets, process tree snapshot on a fake `/proc`, the controller's
  runtime note and process snapshots, service starts, `px4_mode`, the Mission
  Exit cause, quiet idle flights, the journal tail; the manifest contract in
  `test_flight_data_recorder.py`), Contracts (`check_runtime`), Core (the
  producer's gap, with the W7 6.4 values), the CLI's complete-flight fixture,
  the log budget's classifier. The FAST suite on int1 passed every stage but
  the CLI fixture (fixed after, CLI flight tests 51/51); the logging lint is
  clean on every III package; the Configuration schema and freshness checks
  pass (no parameter changed).
- SIM on int2 (sim-slot PASS, RTF mean 0.98), one soak cycle of
  `inspection-production` (flight `2026-12-12_12-43-20Z`): `runtime` and
  `processes.jsonl` written; 16 `px4_mode` events (Hold, Takeoff, External 6
  for the Custom Operation, Inspection Demo, Reach Cable, Land on the cable,
  Cable Charging, Leave Cable, Hold, Land); `mission_ended` with `exit_reason:
  operator mode change`, `px4_mode: Hold`; 15 `goal accepted` lines; the
  Custom Operation's dispatch with its arguments and both outcome lines
  (`cable_aware_fly_to_position` failed after 0.2 s, `fly_to_position`
  succeeded after 27.6 s). `verify` warned only that the boot-level services
  started in that flight had no command line; fixed (a service start names no
  pid), and the next flights verified `runtime OK, 16/16 processes' command
  lines`.
- Found on the way, outside this change (for the coordinator): in that cycle
  the cable-aware staging fly-to failed at once with `CableAwareTrajectoryPlanner:
  generated trajectory violates cable clearance: reference 21 of 77 at
  [1.32, -1.15, 2.28] is 2.00 m from line 3`: the planner rejected its own
  path at exactly the clearance (likely the same float/limit equality class
  as S008); the harness then staged with a plain fly-to.

## 7. Open items

- **User decision: the aircraft log level.** Recommended default: keep INFO
  on the aircraft (CPU, and the 12-09 audit's budget) and keep SIM at DEBUG
  for development, but treat SIM analyses that need DEBUG as a sign that a
  line belongs at INFO. The alternative, DEBUG on the Pi for the controller
  and the executor, is about 1,100 more lines/min (18/s in a SIM fly-to,
  most of them per reference cycle), about 0.4 % of a core and 20× the
  `/rosout` volume in the bag.
- **User decision: camera images.** Not recorded (2026-11-24). A perception
  failure is then inferred from Hough's and pl_dir's outputs. Recommended
  default: no change; if wanted, a 1 Hz compressed frame during line
  maneuvers (needs a JPEG encoder on the Pi; measure first).
- **SIM only: the system daemon's own log.** In the devcontainer the daemon
  logs to `runtime/system_manager.log`, which no flight copies (on the Pi it
  logs to the journal, which every flight copies). A SIM investigation of the
  daemon reads that file by hand.
- **The PX4 link's callback queue overflow** (06:40:32 in
  `2026-12-12_06-21-34Z`): the journal shows it, not which client was slow
  (the system daemon or the Runtime API). Not diagnosable from the record;
  low priority until it shows on the Pi.
- **Operator events at a power loss**: the last up to 5 s of Runtime API
  events are copied only at the next cut of their own flight; after a power
  loss the next daemon start does not copy them into the cut-off flight (they
  stay in the Runtime API's session file on the Pi).
- **ULog**: motor outputs, vibration and EKF internals are only in the ULog,
  which stays on PX4's SD card until `iii flight-data pull`. Pull after every
  field session; `verify` warns while a flown flight's log is not here.
