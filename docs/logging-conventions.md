# Logging conventions

What III's processes log, at which level, and how often. The logging audit of
2026-12-09 found the volume low but the noise high (87 % of the WARN and
ERROR lines of a field day were noise), silent failure paths on decisions
that matter, and log statements that fire at sensor rate in a fault. These
rules keep the logs useful; `scripts/lint/check_logging.py` and
`scripts/workspace/check_log_budget.py` enforce them.

## 1. Levels

| Level | Use |
|---|---|
| ERROR | A fault that loses function or data and that the operator or a developer must act on: a required node failed, a write failed, a reference was lost. |
| WARN | Degraded but continuing; an operator request refused because of a condition that should not hold (an optional capability down, a sensor stalled, a retry under way). |
| INFO | A state change the operator cares about: lifecycle results, mission and maneuver start and end with their outcome, goals accepted or refused, gate decisions, parameter changes taking effect, recoveries. |
| DEBUG | Everything else. |
| FATAL | Only right before the process exits. |

An expected refusal (the system is not booted, no capability, invalid
input) is one WARN line: never a traceback, never ERROR.

**The aircraft log at INFO.** The devcontainer's `setup/node_log_levels.bash`
runs the maneuver controller, trajectory generator, mission executor,
behaviour trees and PX4 modes at DEBUG; a Pi's `/etc/iii/runtime.env` sets no
`<NODE>_LOG_LEVEL`, so every node logs at INFO on `real`, `opti_track` and
`hil` (flight.yaml `runtime.log_levels` says which levels a flight ran with).
A decision or fact that an investigation needs (a goal accepted and with
which request, an operation's outcome, the values a guard decided on) is
INFO or above, never DEBUG only: a SIM investigation that leans on DEBUG lines
has none of them on the aircraft
([flight record audit](flight-record-diagnosability-audit-2026-12-12.md)).

## 2. Rate

A log reachable from a subscription, a timer, a behavior-tree tick or a
reference cycle faster than 1 Hz is one of:

- **edge-triggered**: log the transition, keep a flag, log INFO on the recovery;
- `_THROTTLE` (at least 1 s for WARN, 5 s for DEBUG), or `throttle_duration_sec` in Python;
- `_ONCE`, or `once=True` in Python.

Repeated failures are deduplicated by their text and the recovery is logged
once. The Runtime API's `live_domain_state()` and the arming authority's
`logDenial()` are the reference patterns.

## 3. Content

Each message says which component (the logger name and a short subject),
what happened, why (the reason or the exception text), the values that
decided it with units (`2.3 m`, `0.41 rad`, `3.4 s`, `limit 2.0 s`), and the
consequence or the next action ("holding last reference", "retrying in 2 s",
"capability perception unavailable"). Use identifiers that join with other
records: mission ID, maneuver request ID, node name, hold owner, command
request ID. A message that ends in a bare `failed.` says nothing.

A maneuver refusal or failure line (Core, the Custom Operation, the behavior
tree's maneuver nodes, the Runtime API) carries the stable reason code as one
`[reason_code=<CODE>]` (`ManeuverReasonCode`), so the flight record is
greppable by code whatever the message's wording
([maneuver action lifecycle contract](maneuver-action-lifecycle-contract.md),
"Refusal and Failure Reason Codes").

**One decision, one line.** The component that decides logs the decision
once, with the reason; callees return reasons instead of logging their own
warnings (a maneuver server's `NoteGoalRejectionReason`, logged once by
`handleGoal`).

**Every swallowed exception or early error return logs**, under the rules
above, hands the exception to its caller, or carries a `# silent: <reason>`
(`// silent: <reason>`) comment.

## 4. Destinations

- ROS nodes use their ROS logger: it reaches `/rosout` and the process's
  `output.log` in the flight record.
- The system daemon and the Runtime API use Python `logging` with one
  configured handler (`iii_drone_supervision/log_setup.py`,
  `iii_drone_runtime/api/log_setup.py`). Under systemd each line starts with
  its syslog priority (`<3>` ERROR, `<4>` WARNING, `<6>` INFO, `<7>` DEBUG),
  so `journalctl -p warning` finds the warnings. `print()` is for command-line
  output only.
- The Runtime API logs one line per state-changing request (no GETs, no
  `/session/heartbeat`), failures at WARNING; uvicorn's access log is off.
  The line names the request id and the requester (`by <kind> ...`: the
  client's `X-III-Requester` header and address); for a lifecycle command the
  request id is the system daemon's operation id.
- The system daemon logs one INFO line per state-changing request when it
  starts, with its operation id, arguments and requester (`from cli
  iii@int1 pid 4242 "..."`), and one when it ends (INFO done, WARN failed);
  a refused request is one WARN line with the same subject. An action an MCP
  tool or the CLI takes past the daemon is named to it (`record_request`) and
  logged the same way ([Flight data](flight-data.md), "Requests").
- Wrapped processes log at `info` (`node_management_config/*.yaml`
  `log_level`).

## 5. Enforcement

**The lint** runs in each III package's tests (`test/test_logging_lint.py`
in Core, Mission, Configuration, Supervision and Runtime) and on its own:

```bash
python3 scripts/lint/check_logging.py src/III-Drone-Core/src src/III-Drone-Mission/src
```

| Rule | What it rejects | Accepted |
|---|---|---|
| `cpp-callback` | `RCLCPP_INFO/WARN/ERROR` in a C++ callback: a lambda passed to `create_subscription`, `create_wall_timer` or `create_timer`, a method bound with `std::bind` there, a method named `*Callback`, `*Timer`, `tick`, `onRunning`, `computeReference` or `updateSetpoint` | `_THROTTLE`, `_ONCE`, or a `// log: <kind>` marker on the macro's first line or the line above; the marker on the callback's header covers its whole body |
| `py-callback` | `get_logger().info/warn/warning/error` in a function passed to `create_timer` or `create_subscription` | `throttle_duration_sec`, `once`, or a `# log: <kind>` marker |
| `py-silent` | `except ...: pass` or `except ...: return` without a log, in Supervision, Runtime and Configuration | a log call, `return` of the exception, or `# silent: <reason>` |
| `py-print` | `print(` in a Supervision or Runtime module outside `main()` and `if __name__ == "__main__":` | `# log: cli` (command-line protocol output) |
| `bare-message` | a log message ending in a bare `failed.`, `Error occurred.` or `Process is not running.` | a reason |

Marker kinds: `edge <flag>`, `once-per-goal` (a behavior-tree leaf or
maneuver step that runs once per execution), `per-request` (a service or
action callback), `throttled <how>`, `once`.

**The log budget** runs on the flight a SIM or HIL qualification run
recorded:

```bash
python3 scripts/workspace/check_log_budget.py --clean <flight-data>/<profile>/<date>/<flight>
```

It fails when one line template exceeds 60 lines per minute, or (with
`--clean`, a nominal run) when WARN and ERROR lines exceed 5 per minute
(a flight with fewer than 3 such lines in all passes: one edge-triggered
degraded-perception or transport-loss WARN in a short flight is no flood);
`--json` prints the counts for a before/after comparison.

The PX4 link's journal (`mavsdk_server`) counts like any process: its
`Warn` and `Error` lines are WARN and ERROR, except PX4's acknowledgements
of commands III sent over DDS (`Received ack for not-existing command`,
INFO). One more exception, **on `sim` flights only**: `User callback queue
slow` lines with a queue below 50 within 10 s of a PX4 SITL start (the
server's `Discovered 1 component` with no heartbeat timeout in the 20 s
before it, or the 10 s around the start of a flight a boot opened) are
counted as `sitl_start_queue_slow` and not budgeted. PX4 SITL sends its
first seconds of heartbeats far faster than 1 Hz (about 1,100 callbacks/s
for 5 s against 44/s steady, int3 2026-12-12) and the server's queue passes
10 for a moment (it peaked at 27). A real flight controller sends 1 Hz
heartbeats from its boot, so `real`, `opti_track` and `hil` flights never
exempt them; `User callback queue overflown` always counts, and so does a
rediscovery right after a heartbeat timeout in flight (see [Flight data:
The PX4 link](flight-data.md#the-px4-link)).
