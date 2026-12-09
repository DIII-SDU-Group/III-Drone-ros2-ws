# Configuration System

## 1. Purpose

`iii_drone_configuration` provides schema-backed parameter governance for the whole stack:
- file-backed parameter definitions
- runtime declaration and distribution
- validation and constraints
- persistence and profile switching

## 2. Key Components

1. `configuration_server_node.py`
- Optional coordination authority while running.
- Provides manifest, snapshot, durable batch-Apply, and session-status services.
- Handles profile-scoped active parameter-set selection for `real` and `sim`.

2. `tuning.py`
- Owns immutable baselines, monotonic revisions, canonical checksummed WALs,
  atomic checkpoints/selectors, idempotent retries, and crash recovery.
- Keeps the session internal; GUI workflows do not start or end sessions.

3. `parameter_handler.py`
- Parses YAML into structured parameter entries.
- Validates types, ranges, options, and expression-based constraints.
- Detects changed parameters when loading new files.

4. `configurator` abstractions (Python and C++)
- Client-side utilities to declare/get parameters by bundle.
- Used extensively by C++ nodes through `Configurator<T>` patterns.

5. `configuration_client_node.py`
- Client utility (text UI style) for interacting with config services.

## 3. File Model

### 3.1 Profile-Scoped Parameter Sets

Tracked defaults are `config/parameter_sets/{real,sim}/tracked/default.yaml`.
Living selectors and snapshots are rooted below
`$CONFIG_BASE_DIR/iii_drone/`; every set is a standalone ROS parameter file.

### 3.2 Schema Manifest (`config/parameters/parameter_manifest.yaml`)
The schema manifest stores managed parameter definitions with:
- `type`
- `value`
- optional: `constant`, `min`, `max`, `options`

### 3.3 Snapshot Files (`$CONFIG_BASE_DIR/iii_drone/parameter_sets/<profile>/snapshots/*.yaml`)
Saved runtime snapshots use the normal ROS parameter-file format and are managed by the optional configuration server.

## 4. Runtime Selection Logic

`SIMULATION` selects the runtime profile, whose living selector names the active
set. The installed immutable contract maps runtime profiles to parameter profiles
and authenticates the schema and tracked defaults before writable-state use.

Paths are resolved under:
- `$CONFIG_BASE_DIR/iii_drone/...`

## 5. Service Contract Role

Configuration server services are used by:
- core nodes during configuration
- mission and control nodes via configurator access
- supervision/GC tools for live parameter management and profile switching

Only managed nodes may use III managed parameters (the node-side
Configurator). The server serves and reconciles them only for the nodes the
system specification lists for the profile (`managed_parameter_nodes`, from
the managed entities' `parameter_nodes`); any other node that declares them
is refused with a logged reason and a message on
`/configuration/configuration_server/managed_node_refused`. Boot-level
entities (the DDS agent, the arming authority), the system daemon, the
Runtime API and the CLI never use the Configurator; the Runtime API and the
CLI are clients of the server's services. See
[Runtime launch and node graph](runtime-launch-and-node-graph.md), section 8.

High-value services in operations:
- `load_parameters` (load snapshot)
- `save_parameters` (persist current)
- `apply_configuration_transaction` (revision-bound atomic operator batch)
- `get_configuration_session` (durable baseline/revision/pending/fault status)
- `get_configuration_journal` (cursor-bound authoritative WAL backfill)
- `get_parameter_file` (non-destructive arbitrary-set retrieval)

Batch Apply validates every edit before a durable prepare record, applies and
reads back all live values, atomically persists the active set, then durably
commits. Failure compensates prior updates; failed compensation enters an
explicit divergent fault and blocks writes. Restart-required values stay pending
until fresh whole-graph readback after full stop/start or a cold restart.

## 6. Snapshot Retrieval And Mirror Contract

Accepted tuning revisions are published as `configuration_revision` events and
full configuration-domain patches. A missed revision is therefore detectable,
and the next full patch rehydrates parameter and snapshot state without treating
a success toast as synchronization.

The target WAL remains authoritative. The GC mirror authenticates sequence and
checksum continuity, writes each immutable entry beneath
`.iii/operations/<session-id>/journal/`, checkpoints its cursor after every
entry, and acknowledges only the exact target head. Release turnover does not
hide the prior session: retained target sessions remain readable for backfill.
Mirror loss is reported as degraded but does not block a target-durable Apply.

A named snapshot stays on the aircraft. To keep a copy, use **Download** on the
GUI Configuration page. It sends the runtime API's read-only
`configuration.snapshot.download` command, which returns the snapshot YAML after
the runtime has checked its content SHA-256, and saves the file under the
snapshot's file name. Retrieval never loads the set or changes the
active/default selector. `iii config snapshot pull` downloads the same way from
a ground computer. A downloaded set becomes a tracked default only through a
reviewed change to `config/parameter_sets/{real,sim}/tracked/default.yaml` and
its contract hashes; `iii config adopt --from file:<path>` makes that change
(section 7.2).

Named snapshots are not generic cache. Deployment, restart, reconciliation, and
runtime-snapshot cleanup do not prune them, and no operator command deletes
them. Current-session journal compaction is a validated no-op; complete
WAL/checkpoints and retained sessions remain available while mirrors may
reference them.

## 7. Editing Configuration During Development

Configuration is ordinary editable source. Make a focused change in the selected
profile, rebuild the affected III package if required, and use `iii deploy dev`
to synchronize it to the Pi. Keep normal Git history when it is useful, but the
onboard workflow does not require a release ID, source seal, promotion command,
or a signed configuration artifact.

### 7.1 Living Parameters And The Tracked Default

Each runtime keeps a living parameter set per profile. A start only adds new
parameters to it and keeps every value that already exists, so a deployment
never changes an aircraft tuned in the field. A changed tracked default
therefore does not reach an aircraft that already has a living set until it is
synchronized on purpose:

```bash
iii config sync --host <pi> --profile opti_track --dry-run
iii config sync --host <pi> --profile opti_track --mode defaults
```

- `--mode keep` (the default) writes nothing and lists every living value that
  differs from the tracked default.
- `--mode defaults` writes the tracked default's values into the living default
  set (`tracked/default.yaml`) and selects it. `--parameter NAME` (repeatable)
  limits it to those parameters; without it every parameter is set.
- Nothing is overwritten without a copy: the set that is replaced is first
  saved as `snapshots/pre_sync_<UTC time>.yaml` in the same profile, where the
  operator interface can load it again. An active set other than the default
  (a named snapshot, or the runtime snapshot of earlier GUI applies) is left in
  place.

The command runs on the runtime host and picks one of two ways to write:

| The runtime host has | Write | Takes effect |
| --- | --- | --- |
| an active configuration server running this profile (the stack started) | through the server: the local Runtime API's `POST /cli/configuration/sync-defaults` calls the server's `sync_default_parameter_set`, the same durable batch as the GUI's Apply | runtime-changeable values at once (set on every running node and read back); boot-only (`constant`/`static`) values are persisted and pending until their node starts next, as for a GUI apply; a value no running node declares is persisted and taken by its node when it starts |
| no active configuration server (III shut down, or booted with the stack stopped as after every daemon start), or one running another profile | the living files directly; nothing writes them back | at the next system start |
| a configuration server configured but not active | refused: stop the stack (`iii system stop`) or start it | nothing changes |

Through the server the sync is one transaction: the server checks that its
revision and the living default's SHA-256 are still those the plan was made
from, saves the replaced default as the snapshot, applies the values, writes
`tracked/default.yaml` and selects it, then commits the revision to its journal
(the GUI sees the new revision at once). When a step fails, every live value
already set is set back and the default file and selector are restored byte
for byte; the result is `rejected` and nothing changed. When setting a value
back fails too, the result is `partial` (`III_CONFIG_SYNC_PARTIAL`): the server
holds a divergent fault, blocks further writes and retries the exact prior
values itself; the findings name what may differ and the kept snapshot, and
`iii config status` shows the session. A server that runs but that the Runtime
API cannot reach refuses the sync; the files are never written underneath a
running server.

Vehicle gate: on an aircraft profile (`real`, `opti_track`; the host's
provisioned profile decides) PX4 must report the aircraft disarmed and
landed, read from the host's own Runtime API (no Ethernet or other link
requirement). `--force` proceeds only when that state is unknown or cannot be
read; an aircraft reported armed or in flight, even by a stale or disputed
reading, is never written to. `hil` and `sim` fly a simulated PX4 and are not
gated. The Runtime API route applies the same gate again, and refuses during a
mission or custom operation. Refusals are `III_CONFIG_SYNC_VEHICLE_GATE`.

Arming is held at III's arming authority (owner
`runtime_api/configuration_sync`) while the sync writes: the Runtime API route
holds it from the moment its gate passes until the server's result; the file
write asks the Runtime API to hold it (`POST /cli/configuration/sync-hold`,
released after the write, or by the Runtime after a 60 s lease). With III shut
down no authority runs and nothing is held; the result says which applied.

From a ground computer the command runs on the Pi and this checkout's tracked
default travels with it, so an edited default needs no build. A parameter that
is new in the default but not yet in the Pi's installed schema is reported and
left out: it arrives with `iii deploy dev --build`. On the runtime host itself
(the Pi, or the devcontainer for `sim` and `hil`) run it without `--host`.

`iii deploy dev --parameters defaults` runs the same synchronization for the
Pi's provisioned profile after the restart. The restarted daemon boots III by
itself but never starts the stack, so the configuration server is unconfigured
and the sync writes the files. How it runs depends on a fresh vehicle reading
(see [build and environments](build-and-environments.md)): without `--force`
after a fresh disarmed-and-landed reading, not at all after a fresh armed or
flying one, and with `--force` only when no fresh reading arrived within 45 s.
`--parameters keep` is the default.

`iii config sync` writes through the configuration server only while it is
active (the stack started). With III shut down, or booted with the stack
stopped (the state after every daemon start), the server holds nothing and the
files are written directly; they take effect at the next start. A server that
is configured but not active (`iii system start --skip-activate`, `iii system
stop --skip-cleanup`) holds values without serving writes, so the sync is
refused until the stack is stopped or started.

### 7.2 Inspecting The Pi And Adopting Its Values (`iii config`)

`iii config sync` moves values from the tracked default to the Pi. The other
direction, and everything that only looks, has its own commands. They run on
the ground computer (or on the runtime host itself) and read the runtime host
through its Runtime API, routed like `iii flight-data`: `--host <pi>`, else the
selected `--runtime-target`, else the local Runtime API. `--profile` defaults
to the runtime target, else the profile the runtime host runs. Every command
takes `--json` and returns the usual result envelope.

| Command | What it shows or does | Writes |
| --- | --- | --- |
| `iii config status [--profile P]` | active and default set, number of snapshots, how many values differ from the tracked default, boot-only changes pending a restart, the last applied change (journal), and which tracked default the profile draws from (`profiles.json`: `real`/`opti_track` -> `real`, `sim`/`hil` -> `sim`) | nothing |
| `iii config diff [--profile P] [--against tracked\|snapshot:<id>\|file:<path>\|profile:<other>] [--parameter GLOB ...] [--node GLOB ...]` | name, value on the runtime host, the value it is compared with, when it last changed (journal) and whether it is boot-only. `tracked` (the default) is this checkout's tracked default, as `iii config sync` compares | nothing |
| `iii config get <name\|glob> ... [--profile P]` | values on the runtime host beside the tracked default | nothing |
| `iii config history [--profile P] [--parameter GLOB]` | the committed changes of the current tuning session: old and new value, time, origin (`operator_id`) and revision | nothing |
| `iii config snapshot list [--profile P]` | the profile's parameter sets, active and default marked | nothing |
| `iii config snapshot pull [<id> ...\|--all] [--profile P] [--dest DIR]` | copies sets here, by default to `config-snapshots/<profile>/` (ignored by Git), keeping their reference path (`snapshots/<name>.yaml`) | new local files only: an identical file is skipped, a different one is never replaced |
| `iii config adopt [--profile P] [--from live\|snapshot:<id>\|file:<path>] [--parameter GLOB ...] [--node GLOB ...] [--dry-run]` | takes values into this checkout's tracked default | the tracked default and the package manifest of this checkout only |

`--parameter` globs match the full name (`*` also matches `/`); `--node` globs
match the parameter's namespace (its name without the last component, for
example `/opti_track/pose_relay`). Given both, a parameter matching either is
selected.

Where the values come from: for the profile the configuration server runs,
the server itself (live values; a boot-only value set but not yet booted counts
with its pending value). For any other profile, or while the system is
stopped, the profile's active living set on the runtime host's disk, through
the read-only `GET /cli/configuration/living-set` (contract
`ConfigurationLivingSet`); the output says so. Pending boot-only values and the
journal exist only for the profile the server runs. Snapshots are downloaded
through the server's read-only download (`GET
/configuration/snapshots/{id}/download`) or, for another profile, the
living-set route; both carry the content's SHA-256, which the CLI checks.

#### Adopting values into the tracked default

The concrete case is the OptiTrack body-alignment calibration, which the
calibration writes into the `opti_track` living set on the Pi while the
tracked default holds 0.0:

```bash
iii config adopt --profile opti_track --host iii.local \
  --parameter '/opti_track/pose_relay/body_alignment_*' --dry-run
iii config adopt --profile opti_track --host iii.local \
  --parameter '/opti_track/pose_relay/body_alignment_*' \
  --operation-id <id from the dry-run> --confirm --non-interactive
```

1. The source values are read: the Pi's live set (`--from live`, the default),
   a set on the Pi (`snapshot:<id>`) or a pulled file (`file:<path>`).
2. They are compared with the tracked default the profile draws from, limited
   by `--parameter`/`--node` (none: every differing value).
3. The difference is shown and the plan retained (`--dry-run`, then
   `--operation-id ... --confirm --non-interactive`, or answer the prompt).
   The plan pins the values read and the SHA-256 of the tracked default and the
   package manifest; a confirmation is refused when any of them changed.
4. The values are written in place into
   `src/III-Drone-Configuration/config/parameter_sets/<family>/tracked/default.yaml`:
   only the values change; comments, order, block or flow lists and the way
   other numbers are written stay. Refused: parameters missing from the
   tracked default or the parameter manifest, read-only entries, and values
   outside the manifest's type, options, `min` or `max`. `constant: true`
   entries are boot-only parameters (the calibration's are) and are adopted.
5. The package manifest (`config/configuration_contract/package-manifest.json`)
   is regenerated exactly as the package authenticates it: the tracked
   default's SHA-256 in `artifacts` and `tracked_sets`, then `manifest_id` as
   the SHA-256 of the canonical JSON of the manifest without it. The checkout's
   own `iii_drone_configuration` then checks the result as an installation
   does: `load_installed_contract` on the CMake-captured layout and every
   profile's tracked default against the schema. Nothing is written unless the
   candidate passes; the written files are checked again.
6. The family's tracked default is shared: `opti_track` adopts for `real` too,
   `hil` for `sim`. The output names the other profile. When that profile's
   living set on the Pi holds a parameter with another value than the one
   adopted, the parameter is adopted only when `--parameter` names it (a glob
   is enough); the other profile's living value stays until it is
   synchronized. When the other profile's values cannot be read, that is noted.
7. Nothing is written to the Pi and nothing is committed. The result's `Next:`
   lists `git -C src/III-Drone-Configuration diff`, the Configuration tests
   (`colcon test --packages-select iii_drone_configuration`; some tests pin
   tracked default values), the commit, the gitlink bump and lock
   (`./scripts/git/update_submodule_lock.sh`), and later `iii deploy dev
   --build` and `iii config sync --profile <other> --mode defaults` for the
   profile that shares the default (the profile adopted from already has the
   values).

Success evidence is the result `III_CONFIG_ADOPTED`, whose
`payload.contract_check.manifest_id` equals the new `manifest_id` in the
package manifest, and the review diff, which shows only the adopted value lines
and three hash lines. Every refusal (`rejected`) changes no file; run the
dry-run again after fixing its cause. `adopt` needs no disarmed or landed
state, since it only reads the Pi, and it refuses to run on the Pi, whose
checkout deployments overwrite.

## 8. Validation Semantics

`ParameterHandler` enforces:
- strict parameter naming rules
- declared type/value consistency
- range checks and options checks
- cross-parameter expression references (e.g., min/max based on other values)

Implication:
- Parameter files encode both values and constraints, not only flat config values.

## 9. Operational Importance

This subsystem is foundational. Failures here can block bringup of nearly all dependent nodes because configurator lookups and parameter declarations are deep in startup paths.

## 10. Parameter Freshness

### 10.1 The Rule

A parameter the schema (`config/parameters/parameter_manifest.yaml`) does not
declare `constant: true` is runtime-editable: an operator Apply changes it on
the running node. A node therefore reads such a parameter through the
Configurator, or a `Configuration` view of it, each time it uses the value, so
the change takes effect immediately. Reading it once and keeping the value in
a member, a `static` or global, a copy captured by a stored lambda, or an
object built at configure time (a timer period, a filter size, a helper
object's constructor argument) is forbidden. A `constant: true` parameter is
boot-only and may be read once and kept.

A value that must be kept anyway (a timer period, a buffer size) is either
declared `constant: true`, or the object is rebuilt when the parameter changes
and the store is marked on its line or the line above:

```cpp
// iii-parameter-cache: /a/b/period_ms rebuilt on change by OnParameterChange
```

```python
# iii-parameter-cache: /a/b/period_ms rebuilt on change by on_parameter_change
```

The named callback must be defined in the same package, name the parameter in
its body and be registered (referenced somewhere else), for example as the
Configurator's `after_parameter_change_callback`.

### 10.2 Static Test

`src/III-Drone-Configuration/test/test_parameter_freshness_static.py` runs in
the Configuration suite (`colcon test --packages-select
iii_drone_configuration`). It lives beside the schema and scans every
`src/III-Drone-*` and `tools/III-Drone-*` package of the workspace from one
place (`test/`, `build/`, `install/` and nested submodules are skipped; outside
a workspace checkout it is skipped). The scanner,
`test/parameter_freshness_scan.py`, also prints the full report:

```bash
python3 src/III-Drone-Configuration/test/parameter_freshness_scan.py          # table
python3 src/III-Drone-Configuration/test/parameter_freshness_scan.py --json   # all findings
python3 src/III-Drone-Configuration/test/parameter_freshness_scan.py --keys   # list keys
```

How it works:

- Reads are `GetParameter`/`get_parameter` calls (Configurator, `Configuration`
  views, and the node's own `get_parameter` of a schema name), calls of helper
  wrappers whose parameter becomes the name (`getDouble(configuration, "/x")`),
  and calls of functions whose return value carries a parameter value
  (`referenceSafetyConfig()`).
- Names are resolved from literals, `constexpr`/`const` string constants,
  concatenations, f-strings and small name-builder functions; an unresolved
  part becomes a wildcard that is matched against the schema (`/a/*_kp`).
- The value is followed through locals, struct fields, casts, durations,
  `min`/`max`, aggregates and constructors of the package's own types. It stops
  where a computation with runtime state consumes it (`path / velocity`,
  `state += q`, a comparison, an ordinary function call, a method of an object):
  the result is a computation, not the parameter.
- A store is an assignment to a member (`foo_`, `this->foo`, `self.foo`, a
  field of one), a `static`, a namespace- or module-scope variable, a
  constructor member-initializer, a storing method on a member (`emplace`,
  `push_back`, `reset`, `set*`, `register*`, ...), a long-lived object
  (`create_wall_timer`, `create_timer`, `create_publisher`,
  `create_subscription`, `make_shared`, `make_unique`, `new`, threads), a lambda
  capturing the value that is stored or handed to one of them, and an argument
  of a function of the package that itself stores that argument.
- A store of a `constant: true` parameter is allowed; a marked store whose
  callback checks out is allowed; every other store fails unless its key
  (`path::target::parameter`) is in `KNOWN_VIOLATIONS`. A listed violation that
  no longer occurs fails too, so the list only shrinks.

Limits: it is a heuristic over source text, not a compiler. Functions are
matched by name within a package (overloads and virtual overrides are merged);
a value passed into another package's function, through a reference
out-parameter, a container element read back later, or a member that the code
also steps (`++`, `+=`; treated as state, for example a counter seeded from a
threshold) is not followed; a `static` refreshed elsewhere is still reported;
`declare_parameter` return values and plain ROS parameters that are not in the
schema are out of scope. It cannot tell a configure-time copy from a snapshot
taken at an event (a stop trajectory planned with the limits current when it
starts); both are reported.

### 10.3 Runtime Read Tracking

Both Configurators (C++ and Python) record, per node and parameter, how often
and when it was last read (every `GetParameter(s)`/`get_parameter(s)` and every
`Configuration` view read) and when it last changed (a post-set parameter
callback). The cost is one hash lookup, a steady-clock read and two relaxed
atomic updates per read; nothing is published. Each Configurator node serves
its report on demand on `<node>/parameter_read_report`
(`std_srvs/srv/Trigger`, JSON in `message`):

- `parameters`: `name`, `constant`, `reads`, `last_read_age_s`, `changes`,
  `last_change_age_s`, `read_since_change`;
- `stale_after_change`: runtime-editable parameters changed and not read since;
- `read_once`: runtime-editable parameters read exactly once since the
  Configurator was created (configure);
- `never_read`: declared parameters never read.

Purpose: find runtime-editable parameters a running node does not re-read.
Read-only; usable in SIM, HIL or on the aircraft. Prerequisite: the system is
running (`iii system boot`) and the shell is sourced with the workspace
install (inside the devcontainer, or on the Pi).

```bash
ros2 run iii_drone_configuration parameter_read_report --read-once
# Apply a change to a runtime-editable parameter (GUI Configuration page),
# let the node run through the behavior that uses it, then:
ros2 run iii_drone_configuration parameter_read_report --stale
ros2 run iii_drone_configuration parameter_read_report --json   # raw reports
```

Success evidence: `--stale` prints `Nothing to report.` and exits 0 after the
change has been used; a parameter listed as `NOT READ SINCE CHANGE` (exit 1)
is kept somewhere. `--read-once` lists candidates: a runtime-editable
parameter read once at configure and never again. A node that does not answer
within `--timeout` (default 2 s) is left out of the reports; rerun with a
longer timeout. The reports reset when a node is reconfigured.

`src/III-Drone-Configuration/test/test_parameter_read_tracking.py` is the
integration test with real ROS (coordinated test domain): a probe changes
`/control/gains/p` through the node's `set_parameters` service on a Python
Configurator node and on the C++ `configurator_managed_test_node` (plain and
lifecycle) and requires a re-read within 5 s; a parameter the node read only
once stays in `stale_after_change` and `read_once`, and the report tool lists
it.

### 10.4 Known Violations

The static test lists these stored reads of runtime-editable parameters in
`KNOWN_VIOLATIONS` (December 2026). Fix options: (a) read the value at each
use (pass the `Configuration` view instead of the value), (b) rebuild the
object or timer on change and mark the store, (c) declare the parameter
`constant: true`. The decision is per parameter.

| Package | Store (file:line) | Parameters | How it is stored and used | Suggested fix |
| --- | --- | --- | --- | --- |
| Core | `scripts/payload/charger_gripper_node/charger_gripper_node.py:296` | `/payload/charger_gripper/gripper_command_serial_period_ms` | `self.gripper_command_serial_period_ms_` at configure; period of the serial gripper-command timer | (c): a timer period, like `status_timer_period_ms`; nothing needs it changed in flight |
| Core | `charger_gripper_node.py:317`, `:319` | `battery_voltage_avg_filter_size`, `charging_power_avg_filter_size` | members at configure; moving-average window trimmed on every status frame | (a): read at each frame, the buffer is trimmed to the current size anyway |
| Core | `control/maneuver/cable_aware_fly_to_position_maneuver_server.cpp:334`, `:338` | `reached_position_euclidean_distance_threshold`, `/control/trajectory_generator/cable_aware_clearance_m` | `TerminalTrackingHold` built at the end of the maneuver with the arrival tolerance and clearance, kept in `terminal_hold_` and adopted by Hover for the rest of the hold | (a): give the hold the `Configuration` view and read both at each evaluation |
| Core | `cable_takeoff_maneuver_server.cpp:432`, `:436` | `cable_takeoff_reached_pose_norm_threshold` | same terminal hold after cable takeoff | (a), as above |
| Core | `follow_waypoint_path_maneuver_server.cpp:105`, `:231`, `:331` | `reached_position_euclidean_distance_threshold` | same terminal hold (`createTerminalHold()`) after a waypoint path | (a), as above |
| Core | `follow_waypoint_path_maneuver_server.cpp:177` | `/control/trajectory_interpolator/interpolation_max_velocity_m_s`, `..._max_acceleration_m_s2`, `..._max_jerk_m_s3` | `active_constraints_` saved at maneuver start and reused when the path is replanned after a stop (`:296`) | (a): resolve the constraints again when replanning |
| Core | `cable_landing_maneuver_server.cpp:1410`, `:1411` | `hover_on_cable_default_z_velocity`, `hover_on_cable_default_yaw_rate` | passed to `HoverOnCableManeuverServer::Update`, which keeps them as `target_z_velocity_`/`target_yaw_rate_` for the whole hover on cable | (a): hover-on-cable reads its defaults at use when no explicit goal value was given |
| Core | `fly_to_object_maneuver_server.cpp:212` | the seven `controlled_cancel_*` limits | copied into the `ObjectTrackingSession` (`make_shared`) at maneuver start; used if the session is cancelled | (a): the session reads the limits when it cancels |
| Core | `fly_to_object_maneuver_server.cpp:739` | `minimum_target_altitude` | passed to `HoverByObjectManeuverServer::UpdateTracked`, kept as `object_minimum_altitude_above_ground_m_` for the hover by object | (a): read at use in hover-by-object |
| Core | `maneuver_reference_client.cpp:707` | `/mission/reference_loss_timeout_ms`, the six `/mission/reference_continuity_*` tolerances, `controlled_cancel_max_jerk_m_s3`, `controlled_cancel_max_yaw_jerk_rad_s3` | `reference_safety_guard_` rebuilt from `referenceSafetyConfig()` at each `resetReferenceSafety()` (stream start) and used for the whole stream | (a) let the guard take the config at each evaluation, or (b) rebuild it on change |
| Core | `maneuver_reference_client.cpp:759` | the seven `controlled_cancel_*` limits | `reference_loss_stop_trajectory_` planned when a reference-loss stop starts | (a) already holds: the limits are read when the stop starts and the stored object is that stop's plan; keeping it for one stop is reasonable, so the entry can stay accepted |
| Core | `control/maneuver_controller_node/maneuver_controller_node.cpp:649` | `hover_by_object_max_euc_dist` | constructor argument of the hover-by-object maneuver server at configure, kept for the node's lifetime | (a): pass the `Configuration` view (it also bounds `reached_position_euclidean_distance_threshold` in the schema) |
| Core | `control/trajectory_generator.cpp:89` | `/control/trajectory_generator/MPC_use_state_feedback` | function-local `static`, refreshed only when the MPC trajectory is reset (`:253`) | (a): read at each call like the other MPC settings, or (c) if switching state feedback mid-trajectory is unwanted |
| Mission | `behavior/condition_nodes/battery_recharge_condition_node.cpp:80`-`85` | `/mission/bypass_battery_checks`, `/inspection_demo/battery_voltage_threshold_v`, `..._debounce_s`, `/inspection_demo/battery_topic_timeout_s`, `..._check_retry_count`, `..._check_retry_interval_s` | `configured_` cache refreshed at most once per second (CPU work in Mission commit `353d9e9`); a change applies within 1 s | (a): read at each tick (six reads are cheap), or keep the 1 s bound and mark it |

`/payload/charger_gripper/status_timer_period_ms` was declared
`constant: true` (December 2026): it sets the status poll timer at configure.
