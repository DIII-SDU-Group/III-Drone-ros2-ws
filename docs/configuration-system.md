# Configuration System

## 1. Purpose

`iii_drone_configuration` provides schema-backed parameter governance for the whole stack:
- file-backed parameter definitions
- runtime declaration and distribution
- validation and constraints
- persistence and profile switching

## 2. Key Components

1. `configuration_server_node.py`
- The coordination authority, always on while III is booted (section 5.1): a
  plain ROS 2 node, not a lifecycle node, run by the system daemon as a
  boot-level entity.
- Provides manifest, snapshot, durable batch-Apply, default-sync and
  session-status services.
- Handles profile-scoped active parameter-set selection for the booted
  profile.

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
Saved runtime snapshots use the normal ROS parameter-file format and are managed by the configuration server.

## 4. Runtime Selection Logic

`SIMULATION` selects the runtime profile, whose living selector names the active
set. The installed immutable contract maps runtime profiles to parameter profiles
and authenticates the schema and tracked defaults before writable-state use.

Paths are resolved under:
- `$CONFIG_BASE_DIR/iii_drone/...`

## 5. Service Contract Role

### 5.1 Always on while III is booted

The configuration server is a boot-level entity of the system daemon, like the
DDS agent and the arming authority
([Runtime launch and node graph](runtime-launch-and-node-graph.md), section
2.3). It is a plain ROS 2 node; lifecycle nodes are only the managed stack
nodes.

- `iii system boot` starts it for the booted profile (`III_SYSTEM_PROFILE` and
  `III_CONFIGURATION_MANAGED_PARAMETER_NODES` are set on its command line). At
  process start it loads the schema and the profile's active living set, opens
  the tuning session (WAL) and creates every service, then publishes its
  readiness heartbeat `/configuration/configuration_server/heartbeat`
  (`std_msgs/Header`, 1 Hz, `frame_id` = the profile). A server that cannot
  load exits with code 1.
- `iii system start`, `stop` and warm `restart` never start, stop or restart
  it. A start waits for its readiness (up to 60 s) before it configures any
  entity whose nodes use III managed parameters (each has
  `service_depend: configuration_server: ready`), so the managed nodes find it
  ready when they configure. A selected start waits for it while it is still
  starting.
- An exit restarts it after 2 s, doubling for quick exits up to 30 s; a
  heartbeat missing for 15 s (a hung process) restarts it too. `iii system
  shutdown` stops it; a cold full `iii system restart --cold` is a shutdown
  and a boot, so it restarts it like every boot-level entity.
- Every ground-only write holds arming at III's arming authority while it
  runs, whoever calls it (the GUI and `iii` through the Runtime API, the
  parameter cold restart's activation, `iii config sync`, the MCP, a plain
  `ros2 service call`): `load_parameters`, `sync_default_parameter_set`,
  `set_boot_parameter`, `activate_pending_boot_parameters`, and an
  `apply_configuration_transaction` batch with a boot-only value, each with an
  owner of its own (`configuration_server/<service>/<n>`) that ends after 60 s
  at the latest (`arming_hold.py`). With the authority unreachable such a
  write waits up to 5 s for it and is then refused without changing anything.
  A live write (`set_parameter_from_gc`, or a batch of runtime-editable values
  only) holds nothing: it is allowed during an active mission or Custom
  Operation (section 5.1.1), and the mission arms the vehicle itself (Leave
  Cable arms on the cable), which a hold would deny. A live value is taken by
  its node when the node next reads it, so arming while one is written is no
  different from arming just before or after. A snapshot save and setting the
  default hold nothing either. See runtime-launch-and-node-graph.md, "Arming
  authority".
- On SIGTERM it finishes the write in progress (a batch Apply or sync holds
  the server's state lock from start to end; up to 15 s, within the daemon's
  20 s stop timeout), then refuses every further write ("the configuration
  server is stopping; nothing was written") and exits 0. Each WAL record is
  written atomically, so even a hard kill leaves a consistent journal: the
  restarted server continues the same session and revision, and a batch cut
  off between its prepared and commit records is terminalized from the
  observed values at the next full graph pass (committed, aborted, or a
  divergent fault).

Parameters are therefore adjustable whenever III is booted, for the booted
profile, with the stack started or stopped:

| Value | Stack running | Stack stopped |
| --- | --- | --- |
| runtime-changeable, a running node declares it | set on every node that declares it, read back, persisted | - |
| runtime-changeable, no running node declares it | persisted in the active set and held by the server, which sets it on the node when the node starts and announces itself | the same, for every node at the stack's next start |
| boot-only (`constant`/`static`) | persisted, pending until III restarts | the same |

How a node gets its values: a node declares its managed parameters from the
parameter file its process was launched with (the active set resolved when
III booted), then announces itself
(`/configuration/configuration_server/managed_node_available`) at its
configure, and the server sets every runtime-changeable value that differs
from its own. A stack stop and start keeps each node's process, so it is this
reconciliation that brings the values applied in between. Boot-only values are
read only when a process starts: a node refuses to change them live, a
lifecycle stop and start keeps them, and a respawned process reuses its boot's
parameter file. They take effect when III boots again (`iii system shutdown`
and `boot`, a cold full `iii system restart --cold`, or the parameter cold
restart below).

A value no running node declares is accepted by every write path (GUI Apply,
snapshot load, `iii config sync`, the legacy single-parameter service): its
per-parameter result is `persisted; no running node declares it, so its node
takes it when it starts`, and the Runtime API's Apply answer says how many
values were applied live, saved for their node's start, or are boot-only and
pending. Before deciding that no node declares a value, the server reconciles
a node that has just announced itself, so it is set live. A divergent fault
left while no node runs is reconciled from the persisted values (nothing live
is left to set back).

Pending boot-only values survive the stack's stop and the server's restart
within a boot (the journal holds them); a stack start (`iii system start`, the
GUI's Start, `runtime.start` and `runtime.system_start` alike) never confirms
them, since the nodes keep their processes.

**Every boot puts them in force.** The system daemon gives each III boot an
identity (`III_SYSTEM_BOOT_ID`, set on every service it starts at that boot;
an automatic restart of a service within the boot keeps it), and the server's
tuning store remembers the last boot it started in (`boots/<target>--<profile>.json`
under the tuning root). At the server's first start in a new boot, before it
publishes anything, every pending value is recorded as in force (a
`boot-confirmed` journal record, request `system-boot`) with the value the
active set holds: every node process of that boot is launched from that set.
So after `iii system shutdown` and `boot`, an auto-boot, a cold full restart
or the parameter cold restart, nothing is pending, and the flight record's
`parameters_pending_at_boot` does not fire. Nodes start after the server (at
the stack's start): as each appears, reconciliation compares what it holds,
and a boot-only value a running node really holds otherwise than the server's
(a process that did not restart, or a respawned process that reads its boot's
earlier file) is reported as pending (`get_pending_boot_parameters`, the
session status and the flight-record feed), with an error in the server's log,
until that node holds the active value. A server started by hand (no boot
identity) confirms nothing at its start.

The **parameter cold restart** (`runtime.parameter_cold_restart`, "Apply
pending constants" on the GUI's Runtime page) is a cold full restart of III
(the daemon's `restart --cold` without `--select-nodes`: shutdown and boot, the
open flight continues, then a whole start): every process reads the active
set, the restarted server records the values as in force at its start, and
the Runtime API then asks it to confirm from a fresh readback of the whole
graph that no running node holds another value. The configuration server
restarts with that boot like every boot-level entity; its journal session and
revision continue. The stack runs afterwards, also when it was stopped. It is
gated like every constant write: the aircraft disarmed and landed, no mission
or custom operation.

### 5.1.1 Writes during a mission or Custom Operation

The Runtime API's permission gate (`ConfigurationPermissionGate` in
`iii_drone_runtime/api/configuration.py`) decides every write from the GUI,
`iii` and the command dispatcher:

| Write | No mission or operation active | Mission or Custom Operation active |
| --- | --- | --- |
| Apply of runtime-editable values (not constant, not boot-only, not read-only): one parameter, or a batch of only such values | PX4 Hold, or disarmed and landed (aircraft profiles) | allowed, whatever PX4's mode; the node takes the value when it next reads it |
| Apply of a boot-only (`restart_required` node/runtime) or constant value, or a batch holding one | as today (constants: disarmed and landed) | refused ("configuration writes are disabled in Mission mode" / "... while a custom operation action is active"); a mixed batch writes nothing |
| Snapshot save, load, set default; `iii config sync`; the parameter cold restart | as today | refused, as before |

Each parameter's `apply_allowed` and `apply_rejection_reasons` in the manifest
carry this per parameter; the state's `permissions` carry `writes_allowed`
(snapshot and ground-only writes) and `live_writes_allowed` (runtime-editable
Apply). The GUI's Configuration page keeps runtime-editable parameters
editable during a mission and says so; snapshot controls keep the mission
reason. Vehicle state must still be available and fresh on aircraft profiles.
Example: during an inspection mission the operator can change
`/inspection_demo/pylon_structure_extent_m`,
`/inspection_demo/pylon_end_clearance_m`,
`/cable_charging/stop_battery_voltage_v` or
`/control/maneuver_controller/hover_by_object_max_euc_dist` without ending
the mission.

### 5.2 Clients and the managed-node allowlist

Configuration server services are used by:
- core nodes during configuration
- mission and control nodes via configurator access
- supervision/GC tools for live parameter management and profile switching

Only managed nodes may use III managed parameters (the node-side
Configurator; the public charger/gripper driver instead declares plain ROS
parameters with the managed names, which the server serves by name the same
way, docs/charger-gripper-safety.md section 8). The server serves and
reconciles them only for the nodes the
system specification lists for the profile (`managed_parameter_nodes`, from
the managed entities' `parameter_nodes`); any other node that declares them
is refused with a logged reason and a message on
`/configuration/configuration_server/managed_node_refused`. Boot-level
entities (the DDS agent, the arming authority, the OptiTrack pose relay), the system daemon, the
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
reads back all live values (a value no running node declares is persisted
only, section 5.1), atomically persists the active set, then durably commits.
Failure compensates prior updates; failed compensation enters an explicit
divergent fault and blocks writes. Restart-required values stay pending until
a fresh whole-graph readback after III restarts (section 5.1).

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

The command runs on the runtime host and picks one of two ways to write. The
system daemon says whether III is booted and with which profile (when the
daemon cannot be asked, a running configuration server process counts as
booted):

| III on the runtime host | Write | Takes effect |
| --- | --- | --- |
| booted with this profile, stack started or stopped (its configuration server is always on) | through the server: the local Runtime API's `POST /cli/configuration/sync-defaults` calls the server's `sync_default_parameter_set`, the same durable batch as the GUI's Apply | runtime-changeable values at once on every running node (set and read back); a value no running node declares (the stack is stopped, or its node does not run) is persisted and set by the server on its node when the node starts; boot-only (`constant`/`static`) values are persisted and pending until III restarts, as for a GUI apply |
| shut down, or booted with another profile | the living files directly; no server holds them | when III next boots and starts this profile |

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
`iii config status` shows the session. While III is booted the command waits up
to 60 s for the server to answer through the Runtime API (it loads for a few
seconds after a boot, an auto-boot included, or an automatic restart); when it
still does not answer, the sync is refused: the files are never written
underneath a booted III.

Vehicle gate: on an aircraft profile (`real`, `opti_track`; the host's
provisioned profile decides) PX4 must report the aircraft disarmed and
landed, read from the host's own Runtime API (no Ethernet or other link
requirement). `--force` proceeds only when that state is unknown or cannot be
read; an aircraft reported armed or in flight, even by a stale or disputed
reading, is never written to. `hil` and `sim` fly a simulated PX4 and are not
gated. The Runtime API route applies the same gate again, and refuses during a
mission or custom operation. Refusals are `III_CONFIG_SYNC_VEHICLE_GATE`.

Arming is held at III's arming authority while the sync writes: the
configuration server holds it around its batch, as around every write (owner
`configuration_server/sync_default_parameter_set/<n>`, below); the file write
takes a lease hold through the Runtime API (`POST /cli/arming/hold`, owner
`runtime_api/cli/config_sync/<n>`, released after the write, or by the Runtime
when its 60 s lease ends). With III shut down no authority runs and nothing is
held; the result says which applied.

From a ground computer the command runs on the Pi and this checkout's tracked
default travels with it, so an edited default needs no build. A parameter that
is new in the default but not yet in the Pi's installed schema is reported and
left out: it arrives with `iii deploy dev --build`. On the runtime host itself
(the Pi, or the devcontainer for `sim` and `hil`) run it without `--host`.

`iii deploy dev --parameters defaults` runs the same synchronization for the
Pi's provisioned profile after the restart. The restarted daemon boots III by
itself but never starts the stack; the booted III's configuration server runs,
so the sync writes through it (values no running node declares are persisted
for the nodes' start). How it runs depends on a fresh vehicle reading
(see [build and environments](build-and-environments.md)): without `--force`
after a fresh disarmed-and-landed reading, not at all after a fresh armed or
flying one, and with `--force` only when no fresh reading arrived within 45 s.
`--parameters keep` is the default.

`iii config sync` writes through the configuration server whenever III is
booted with the profile, stack started or stopped (the server is always on,
section 5.1); only with III shut down are the files written directly.

### 7.2 Inspecting The Pi And Adopting Its Values (`iii config`)

`iii config sync` moves values from the tracked default to the Pi. The other
direction, and everything that only looks, has its own commands. They run on
the ground computer (or on the runtime host itself) and read the runtime host
through its Runtime API, routed like `iii flight-data`: `--host <pi>`, else the
host stored with `iii host set`, else the local Runtime API. `--profile` (which
of the host's living sets) defaults to the profile the runtime host runs, as
provisioned on it. Every command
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
example `/control/maneuver_controller`). Given both, a parameter matching either is
selected.

Where the values come from: for the profile the configuration server runs,
the server itself (live values; a boot-only value set but not yet booted counts
with its pending value), also while the stack is stopped. For any other
profile, or while III is shut down, the profile's active living set on the
runtime host's disk, through
the read-only `GET /cli/configuration/living-set` (contract
`ConfigurationLivingSet`); the output says so. Pending boot-only values and the
journal exist only for the profile the server runs. Snapshots are downloaded
through the server's read-only download (`GET
/configuration/snapshots/{id}/download`) or, for another profile, the
living-set route; both carry the content's SHA-256, which the CLI checks.

#### Adopting values into the tracked default

The typical case is values tuned on the Pi that should become the tracked
default, for example gains tuned in the `opti_track` living set:

```bash
iii config adopt --profile opti_track --host iii.local \
  --parameter '/control/maneuver_controller/cable_landing_line_pid_along_k*' --dry-run
iii config adopt --profile opti_track --host iii.local \
  --parameter '/control/maneuver_controller/cable_landing_line_pid_along_k*' \
  --operation-id <id from the dry-run> --confirm --non-interactive
```

The OptiTrack body-alignment calibration and the pose relay's settings are no
managed parameters (they are aircraft host state: the calibration file and
`/etc/iii/opti_track.env`, see
[OptiTrack lab readiness](opti-track-lab-readiness.md#how-the-aircraft-uses-motion-capture)),
so they are never adopted into a tracked default.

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
   entries are boot-only parameters and are adopted.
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
  : a bound is a number or an expression of numbers, parameter references,
  `+ - * /`, parentheses and `min(...)`/`max(...)`; for example the
  charger/gripper board thresholds take `min: max(1948, /payload/charger_gripper/board_threshold_low_mode3_mode1)`
  and `max: min(2148, /payload/charger_gripper/board_threshold_high_mode3_mode1)`
  (their own range and LOW <= HIGH). A refused change names the parameter, its
  value and the bound, with the expression for a computed bound; the edited
  parameters are checked first, so raising LOW above HIGH reports LOW
  ("... = 2130 is above schema maximum 2120 (min(2148, ...))")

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

A value that must be kept anyway is handled in one of three ways:

1. Declared `constant: true` (a timer period, a buffer size that nothing
   needs changed in flight).
2. Rebuilt on change: the object is rebuilt when the parameter changes, and
   the store is marked on its line or up to four lines above:

   ```cpp
   // iii-parameter-cache: /a/b/period_ms rebuilt on change by OnParameterChange
   ```

   ```python
   # iii-parameter-cache: /a/b/period_ms rebuilt on change by on_parameter_change
   ```

   The named callback must be defined in the same package, name the parameter
   in its body and be registered (referenced somewhere else), for example as
   the Configurator's `after_parameter_change_callback`.
3. Per-event snapshot: a plan computed from the values current when an event
   begins and kept, unchanged, until that event ends (for example a bounded
   stop, which a mid-stop change must not reshape); the next event reads the
   values again. The store is marked on its line or in the comment lines
   directly above it, with the parameter (a glob is allowed) and the reason:

   ```cpp
   // iii-parameter-snapshot: /control/maneuver_controller/controlled_cancel_* <reason>
   ```

   ```python
   # iii-parameter-snapshot: /a/b/limit <reason>
   ```

   The name must match a schema parameter and the reason must not be empty.

A value read through a `Configuration` view inside a function the object
calls at each use (a `std::function<double()>` source capturing the view, as
the terminal tracking hold and the reference safety guard take) is a fresh
read, not a store.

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
- A store of a `constant: true` parameter is allowed; a store marked
  `iii-parameter-cache:` whose callback checks out is allowed; a store marked
  `iii-parameter-snapshot:` (on its line or in the comment lines directly
  above it, naming a schema parameter, with a reason) is allowed; every other
  store fails unless its key (`path::target::parameter`) is in
  `KNOWN_VIOLATIONS`. A listed violation that no longer occurs fails too, so
  the list only shrinks. A marker that does not cover a stored read of its
  parameter, a cache marker whose callback does not check out, and a snapshot
  marker without a schema name or a reason fail the test.

Limits: it is a heuristic over source text, not a compiler. Functions are
matched by name within a package (overloads and virtual overrides are merged);
a value passed into another package's function, through a reference
out-parameter, a container element read back later, or a member that the code
also steps (`++`, `+=`; treated as state, for example a counter seeded from a
threshold) is not followed; a `static` refreshed elsewhere is still reported;
`declare_parameter` return values and plain ROS parameters that are not in the
schema are out of scope. It cannot tell a configure-time copy from a snapshot
taken at an event (a stop trajectory planned with the limits current when it
starts); both are reported, and the second is marked `iii-parameter-snapshot:`.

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

`KNOWN_VIOLATIONS` in the static test is empty (December 2026): a new
stored read of a runtime-editable parameter fails the test and is fixed, not
listed. The stored reads the test found when it was introduced were resolved
as follows; `MPC_use_state_feedback` went with the legacy MPC trajectory
generator.

- Declared `constant: true` (boot-only; the tracked defaults are unchanged):
  `/payload/charger_gripper/status_timer_period_ms`,
  `gripper_command_serial_period_ms`, `battery_voltage_avg_filter_size` and
  `charging_power_avg_filter_size` (since protocol v2
  `battery_voltage_average_frames` and `charging_power_average_frames`).
- Read at each use:
  - the terminal tracking hold (cable-aware fly-to, cable takeoff, waypoint
    path, and the Hover that adopts it) reads
    `reached_position_euclidean_distance_threshold` or
    `cable_takeoff_reached_pose_norm_threshold` and
    `/control/trajectory_generator/cable_aware_clearance_m` at every
    evaluation. The arrival tolerance gates only the non-convergence and
    authority timers; a larger clearance shrinks the correction ball, and a
    measured clearance below it (plus the 1 mm numeric margin of
    `docs/maneuver-action-lifecycle-contract.md`, Cable-Aware Planner
    Clearance) fails the hold into its committed stop, naming the measured,
    target and required distances;
  - hover on cable (since the cable landing rework of 2026-12-11 only Leave
    Cable's release push uses it) reads
    `hover_on_cable_default_z_velocity` and `_yaw_rate` at every reference;
  - hover-by-object reads `hover_by_object_max_euc_dist` and
    `minimum_target_altitude` at use;
  - the ground estimator reads `ground_estimate_max_rise_m` at every sample
    ([maneuver lifecycle contract](maneuver-action-lifecycle-contract.md),
    "Ground Estimate");
  - the in-transit following-error guard (fly-to-position, cable-aware
    fly-to, waypoint path, fly-to-object, hover-by-object) reads
    `transit_following_error_limit_m` and `_duration_s` at every reference it
    compares and whenever terminal tracking would start
    ([maneuver lifecycle contract](maneuver-action-lifecycle-contract.md),
    "Transit Following Error");
  - the fly-to-object tracking session reads the `controlled_cancel_*` limits
    at each certified stop and when a cancellation starts;
  - the waypoint path reads the interpolator limits (speed, climb, descent,
    acceleration, jerk) whenever it plans, including when a stop replans the
    rest of the path; a goal cannot override them;
  - the maneuver reference client's continuity guard reads the
    `/mission/reference_continuity_*` tolerances, the cancel jerk bounds,
    `interpolation_max_jerk_m_s3` (the envelope allows the larger jerk) and
    `/mission/reference_loss_timeout_ms` at every evaluation, the hand-over
    check of a successor in motion included; a tightened
    envelope latches the fault and begins the bounded stop, as any violation
    does;
  - Core's cable landing reads the same acceleration tolerance and jerk
    bounds, and `/control/dt`, at the start of each landing (HoverOnCable at
    the start of each push) to size its push ramps so that the envelope holds
    at the executor's setpoint period;
  - the Mission battery check reads `/mission/bypass_battery_checks` and the
    five `/inspection_demo/battery_*` settings at every tick (the 1 s cache is
    gone).
- Per-event snapshot (`iii-parameter-snapshot:`): the reference-loss stop is
  planned with the `controlled_cancel_*` limits current when it begins and
  flown to completion; the next stop reads them again.

## 11. Schema Consistency

Every managed parameter a node uses must match the schema
(`config/parameters/parameter_manifest.yaml`), the tracked default its profile
maps to (`config/configuration_contract/profiles.json`) and the managed nodes
the system specification serves (`parameter_nodes` in Supervision
`system_spec.py`). Two tests in the normal suites check this before anything
boots. Neither needs hardware, PX4 or a running system.

### 11.1 Static Test

`src/III-Drone-Configuration/test/test_parameter_schema_consistency.py` runs in
the Configuration suite (`colcon test --packages-select
iii_drone_configuration`, about 10 s). It uses the freshness scanner's
inventory (`parameter_freshness_scan.inventory_workspace`): every declaration
(`DeclareParameter`/`declare_parameter`, `DeclareParameters`, the
`ConfigurationEntry`/`configuration_entry_t` view entries, entries added to an
entry vector, brace pairs in a `CreateConfiguration` list, declaring helper
wrappers) with its name and declared type, and every read (`GetParameter(s)`,
a managed `get_parameter`, read wrappers), with names resolved as in section
10.2 and range-for/`for` loops over literal lists expanded. The test's
`NODE_SOURCES` says which code declares each node's parameters. For every
profile it checks:

- (a) a declared parameter is in the schema with the same type, and the code
  runs in a node the specification serves for that profile;
- (b) a read parameter is in the schema, and some node declares it;
- (c) every schema parameter is declared by some node, unless `SCHEMA_ONLY`
  lists it with the profiles that read it otherwise (launch files, the pose
  relay);
- (d) the tracked default holds every parameter the profile's nodes declare,
  nothing that the nodes of the profiles sharing it do not declare, and each
  value with the schema type (an integer for a float parameter is refused at
  declaration). Every tracked default must hold the whole schema
  (reconciliation refuses a set whose inventory differs), so a parameter only
  one family's nodes use is inert in the other family's set; `FAMILY_INERT`
  lists those with the reason (the charger/gripper driver's parameters in `sim`,
  the other family's TF extrinsics);
- (e) a `SCHEMA_ONLY` parameter is `constant: true`, and a parameter marked
  `iii-parameter-cache:` is not;
- (f) a declared parameter is read somewhere;
- a view entry is declared by the same node, and a name the scanner cannot
  resolve is reported as unresolved unless `DYNAMIC_NAMES` lists it.

Current findings are in `KNOWN_FINDINGS`, each with a TODO; a new finding
fails, and a listed one that no longer occurs fails too. Print the full report:

```bash
python3 src/III-Drone-Configuration/test/test_parameter_schema_consistency.py   # all findings
python3 src/III-Drone-Configuration/test/parameter_freshness_scan.py --inventory # every declaration and read
```

Limits: the scanner is a heuristic over source text. A read is matched against
the declarations of all nodes, not of the node that runs it, and a read through
a `Configuration` view is not checked against that view's entries. A parameter
that is read and then ignored counts as read (the cable-landing safety margins
in [field readiness](field-readiness-todo.md), "Unused parameters to retire"). The Configurator API carries no
constness, so (e) covers only what the code expresses.

### 11.2 Dry Configure

`src/III-Drone-Supervision/test/test_dry_configure.py` runs in the Supervision
suite (`colcon test --packages-select iii_drone_supervision`) with real ROS in a
domain of its own (`domain_coordinator`, discovery on localhost). It needs the
workspace built (Configuration, Core, Mission, Simulation and Supervision from
the same sources); it skips when a package is not installed, and
`III_SKIP_DRY_CONFIGURE=1` skips it locally. For each profile it seeds a
private configuration root from the installed contract, starts the
configuration server as the specification starts it (with its managed-node
allowlist), and launches the profile's
managed-parameter entities one at a time, as the system daemon does. A
lifecycle node is configured and must succeed; every node of the process that
declares managed parameters must be served by the server, and each declared
parameter must be in the tracked default with the tracked value and type. Its
own `KNOWN_FAILURES` list works like `KNOWN_FINDINGS`. The mission executor's
behavior tree node (Mission `TreeProvider`) is checked as a managed parameter
node of its own. `custom_operation` is checked only to survive its
declarations: it spins only after PX4 has registered its mode, so without PX4
nothing can read its values.

Success evidence: both tests pass, and the dry-configure output lists every
managed parameter node of every profile under "Dry-configure coverage" with
the number of parameters checked.
