# Supervision And Process Management

## 1. Purpose

`iii_drone_supervision` provides the workspace runtime-management plane. It combines:

- the canonical system launch graph
- daemon-managed system services
- lifecycle dependency handling
- managed external-process wrappers
- a background daemon used by the III CLI

## 2. Main Components

1. `system_spec.py`
- Canonical description of the runtime graph.
- Defines system entities, daemon-managed services, profile membership, lifecycle metadata, and dependency edges.

2. `launch/system.launch.py`
- Direct ROS 2 launch entrypoint for the canonical graph.

3. `system_manager.py`
- Owns `LaunchService`.
- Owns daemon-managed services.
- Tracks process start/exit state.
- Instantiates the `Supervisor`.
- Serves boot/start/stop/restart/shutdown/status operations.

4. `system_daemon.py`
- Background Unix-socket daemon wrapping `SystemManager`.
- Primary integration surface for `iii system ...`.

5. `supervisor.py`
- Lifecycle dependency engine.
- Builds transition trees and performs ordered managed-node operations.

6. `managed_node_wrapper.py` + `managed_process.py`
- Wrap arbitrary shell commands/processes or nested launch fragments into lifecycle-compatible control points.

7. `service_manager.py`
- Starts, stops, restarts, logs, and monitors daemon-managed services that are not ROS lifecycle nodes.

8. `recovery.py`
- Restart policy and recovery tracker: brings back an entity that went down on its own (section 10).

## 3. Supervision Configuration Model

There are two related configuration layers.

### 3.1 Canonical system specification

The source of runtime truth is:

- `iii_drone_supervision/system_spec.py`

For each entity it defines:

- stable `entity_id`
- launch factory
- profile membership
- optional `ManagedNodeSpec`
- respawn policy and restart policy (automatic recovery, section 10)

For each daemon-managed service it defines:

- stable `service_id`
- command factory
- profile membership
- `scope`: `boot` (a boot-level entity) or `start` (a stack service)
- restart policy (`restart_delay_sec`, `restart_backoff_max_sec`,
  `health_restart_after_sec`)
- readiness topic checks
- `status_topic`: the service's own `DiagnosticStatus`, whose message the
  status shows as its `detail` (and a not-ready reason carries)
- `sources` or `external`: where its source is, for the managed-parameter
  test (a boot-level entity must not use the Configurator)

For each entity, `parameter_nodes` lists the nodes it runs that use III
managed parameters; the configuration server serves only those.

For each managed node, lifecycle metadata includes:

- `node_name`
- `node_namespace`
- optional `config_depend`
- optional `active_depend`
- optional `service_depend`

This system specification can generate the supervision model consumed by `Supervisor`.

### 3.2 Process-wrapper configurations

Wrapped external processes are defined by:

- `node_management_config/*.yaml`

These files describe commands, working directories, and monitor settings for managed wrapper entities.

Daemon-managed services are not process-wrapper configurations. They are declared in `system_spec.py` and owned directly by `SystemManager`.

## 4. Dependency Graph Behavior

Supervisor-enforced lifecycle behavior includes:

- a node must only be activated when specific dependencies are active/configured.
- stop/shutdown operations can optionally ignore dependencies.
- selected-node operations support partial system control.

Lifecycle dependencies are declared alongside the canonical launch graph and consumed by the runtime manager.

Service dependencies are evaluated by `SystemManager` before lifecycle transitions are requested. If a selected node requires a service that is not ready, the selected operation fails. During full-system start, nodes blocked by service readiness are left inactive while other eligible nodes are started.

## 5. Managed Process Configurations

`node_management_config/*.yaml` defines wrapped command processes, for example:

- `cable_camera.yaml` -> usb_cam command
- `sim_assets_launch.yaml` -> simulation asset launch manager
- `tf_real_launch.yaml` / `tf_sim_launch.yaml` -> TF launch managers

Each config contains:
- command
- working directory
- monitor command definitions (typically topic checks)
- monitor/start timeout periods

#### Which file is read

The installed copy is the one authoritative file on every host:

```text
<install>/share/iii_drone_supervision/node_management_config/<name>.yaml
```

`system_spec.py` (`resolve_node_management_config`) passes this path to the
wrapper; the source tree and the former `NODE_MANAGEMENT_CONFIG_DIR` variable
are not consulted. On the Pi, `iii deploy dev --build` installs a copy, so an
edit on the Pi belongs in `/home/iii/ws/install/share/...` (and in `src/` on the
workstation, or the next deploy overwrites it). In a `--symlink-install`
development build the installed file is a symlink to
`src/III-Drone-Supervision/node_management_config/`, so a source edit is live
there; a new file needs `colcon build` to be installed.

#### When it is read

The wrapper reads the file when its process is launched (`iii system boot`)
and again before every start of the managed process, that is on every
activation:

- warm restart (`iii system restart --select-nodes <entity>`: deactivate ->
  activate) and cold restart (`... --cold`: cleanup -> configure -> activate,
  with a wrapper respawn) both start the process from the file as it is now;
- `${...}` is expanded again in the wrapper's environment, which is fixed when
  the wrapper is launched;
- each start logs `Using process management configuration '<file>':
  command='<expanded command>'`, and, when the command differs from the
  previous load, `Process management command changed since the previous load:
  previous='...', current='...'` (other changed fields are listed by name);
- a file that no longer loads, or that changes `node_name`/`node_namespace`
  (the supervisor addresses the wrapper by the identity in `system_spec.py`),
  fails the activation with an error naming the file instead of starting the
  previous command;
- a running process keeps the configuration it was started with until it is
  stopped; a changed monitor rebuilds the monitor subscriptions at the next
  start.

These wrappers are useful where:

- the wrapped executable is not lifecycle-native
- a nested launch fragment should appear as one managed entity
- process-level monitoring should stay inside the supervision package

`configuration_server`, `micro_ros_agent`, `arming_authority` and, in
`opti_track`, the OptiTrack pose relay `opti_track_pose_relay` are
boot-level entities: supervised processes (not lifecycle wrappers) that run
whenever III is booted. `iii
system boot` starts them, `iii system shutdown` stops them, and `iii system
start`, `stop` and warm `restart` leave them alone unless named in
`--select-nodes`. An exit restarts them with a bounded backoff (2 s doubling
up to 30 s for quick exits); the arming authority is also restarted when its
status heartbeat stays away for 10 s. Each exit and restart is logged, noted
in the open flight's timeline and written to the daemon's journal (section
10). A boot-level entity never gives up restarting, but after 5 automatic
restarts in a row (no run lasted 60 s) its health is an error; a stack
service (`opti_track_pose_relay`) gives up after 5 and stays down until
`iii system service start <service>`. The configuration server is restarted
when its heartbeat stays away for 15 s, and a stop gives it 20 s to finish a
write in progress (it exits on SIGTERM once that write ends). They can still be
controlled by hand:

```bash
iii system service start micro_ros_agent
iii system service stop micro_ros_agent
iii system service restart micro_ros_agent
```

The agent's readiness is based on FMU topic heartbeats, so the process can be
alive while PX4 is unavailable; `iii system start` waits for it. Every entity
whose nodes use III managed parameters depends on `configuration_server:
ready`, so `iii system start` waits for the configuration server the same way
and the managed nodes find it ready when they configure. Because it stays up
while the stack is stopped, parameters can be read and written for the booted
profile at any time ([Configuration system](configuration-system.md), section
5.1). The relay is ready only while it forwards motion-capture poses to PX4,
which needs a valid body-alignment calibration; its status detail says
`forwarding: ...` or `not calibrated: <reason>` (see
[OptiTrack lab readiness](opti-track-lab-readiness.md#how-the-aircraft-uses-motion-capture)). See
[Runtime launch and node graph](runtime-launch-and-node-graph.md), sections
2.3 (boot-level entities), 7 (arming authority) and 8 (managed parameters).

## 6. System-Level Effect

The supervision layer turns the canonical launch graph into a managed, dependency-aware runtime.

Without it, startup sequencing and error recovery would become manual and fragile.

## 7. Practical Bringup Semantics

Workflow (in the SIM devcontainer; on a provisioned Pi the daemon has
already done step 1 by itself, see section 8, and `iii system boot` only
opens the tmux session):

1. `iii system boot`
   - starts `iii-system-daemon.service` through systemd if needed
   - boots the canonical launch graph for the selected profile
   - starts the boot-level entities (`configuration_server`, `micro_ros_agent`,
     `arming_authority`; in `opti_track` also `opti_track_pose_relay`)
   - returns a tmux session description to the CLI

Daemon service control is available through:

```bash
iii system daemon start
iii system daemon stop
iii system daemon restart
iii system daemon status
iii system daemon logs --follow
```

2. CLI creates a tmux session
   - one pane typically runs `iii system status --watch`
   - other panes tail per-entity logs via `iii system logs <entity_id> --follow`

3. `iii system start`
   - starts the stack services (never a boot-level entity)
   - waits for the services the nodes depend on (the configuration server's
     and the agent's readiness; in `opti_track` the pose relay's)
   - configures and activates managed nodes in dependency order
   - leaves service-blocked nodes inactive and reports them

`iii system stop` stops the managed nodes and the stack services; the
boot-level entities keep running until `iii system shutdown`.

This means:

- launch is the canonical source of process existence
- systemd is the process owner for the III daemon
- daemon-managed services are owned by the daemon
- the daemon is the canonical source of process status and control
- supervision logic remains the source of lifecycle ordering
- tmux is an operator visibility layer, not the startup mechanism

Environment and profile selection are controlled by `setup/*.bash`, the system profile resolution in `system_spec.py`, and the CLI/daemon handshake.

### 7.0 The daemon's stop

systemd stops the daemon (`iii system daemon stop|restart`, a deploy, a
provisioning, a shutdown of the host) with SIGTERM to the daemon alone:
`KillMode=mixed` in `iii-system-daemon.service` (also the Runtime API's and
the PX4 link's units, `deployment/systemd` and `tools/systemd`), so its
children get no signal from systemd. Before 2026-12-14 systemd signalled the
whole control group: the arming authority, the configuration server and the
DDS agent exited while the daemon still ran, were restarted as "recovered",
and a new rosbag started during the stop (field day 2026-12-14, both deploys).

On SIGTERM the daemon first marks itself stopping (`begin_daemon_stop`):
from then on an exit of an entity or boot-level service is its own stop,
recorded as `node_stopped` with reason `daemon stop (return code N)`, never
an unexpected exit: no automatic recovery or restart, no new bag. The open
flight gets `daemon_stopping` (the signal, the announced operation and its
requester). Then, in order (`finish_daemon_stop`): the open flight is closed
(`daemon_stop`; the recorder stops with SIGINT and its bag is finalized and
reindexed within a few seconds), the arming hold client stops, and the
manager stops the managed nodes and the boot-level entities. All of it fits
the unit's 20 s stop timeout; systemd SIGKILLs what is left after it.

### 7.1 Refused in flight

The system daemon decides, right before a queued lifecycle command runs, from
PX4's armed and landed state on its own PX4 link (`lifecycle_gate.py`; arming
audit D1 and D9). Every entry point gets the same answer, because every entry
point reaches the daemon: `iii system ...` on the Pi (the laptop routes it
there over SSH), the Runtime API and the GUI, and the MCP (which runs the
CLI). The Runtime API and the GUI add no vehicle gate of their own.

On `real` and `opti_track`, while PX4 reports the aircraft armed or in the
air, these are refused:

| Command | Why |
| --- | --- |
| `iii system stop`, whole stack | III's PX4 modes go away |
| `iii system restart`, whole stack, warm or `--cold` | the modes go away; a cold restart also stops the DDS agent and the arming authority |
| `iii system shutdown` | the modes, the DDS agent (the PX4 bridge) and the arming authority stop |
| `iii system service stop|restart micro_ros_agent` (or `--select-nodes micro_ros_agent`) | the PX4 bridge is cut |
| `iii system service stop|restart arming_authority` (or `--select-nodes arming_authority`) | every hold is voided |
| `iii system daemon stop|restart`, `POST /runtime/daemon/restart`, MCP `system daemon_restart` | III shuts down with the daemon |

- A vehicle state PX4 has not reported (no heartbeat on the PX4 link, no
  armed or landed state yet) is refused too. `--force` (the API's `force`,
  the GUI's "Override an unknown vehicle state", the MCP's `force`) overrides
  only that, never an armed or flying aircraft.
- Never refused: `iii system boot` (also auto-boot), `iii system start`,
  every command with `--select-nodes` of managed nodes (the charger/gripper
  node restarted on the cable) and `iii system service start`. They are
  in-flight recovery actions. A gripper-node restart on the cable holds
  arming while it runs, so the mission's arm on the cable retries for about
  8 s.
- `sim` and `hil` fly a simulated PX4 and are never refused in flight.
- The refusal names its reasons: `{"ok": false, "code":
  "LIFECYCLE_REFUSED_IN_FLIGHT", "error", "refusals": [{"code", "reason",
  "resolve", "overridable"}], "overridable"}`. The daemon logs it.
- The daemon cannot refuse its own stop, which systemd runs, so `iii system
  daemon stop|restart` and the Runtime API's daemon route ask it first
  (`{"command": "lifecycle_check", "operation": "daemon_stop"}`). A daemon
  that is not running has nothing to protect; one that does not answer leaves
  the state unknown, which `--force` overrides.
- **The arming authority in use (D9).** Stopping or restarting
  `arming_authority` by itself is refused on every profile while another
  owner holds arming (the authority's own status lists them; `--force` does
  not override it): wait until those holds are released. An authority whose
  status is stale holds nothing for PX4, so restarting it is allowed.

`iii deploy dev`, `iii deploy missions` and `iii host provision` restart the
daemon too; their own vehicle gate on the laptop follows the same rule
(armed or in flight never overridden, an unreadable state overridden by
`--force`) and adds the Ethernet requirement.

Every lifecycle command also holds arming while it runs (an operation hold,
`system_daemon/lifecycle/<n>`; the daemon's automatic recovery attempts
excepted, section 10; see
[runtime-launch-and-node-graph.md](runtime-launch-and-node-graph.md),
"Arming authority").

## 8. Auto-boot

On a provisioned Pi the system daemon boots III by itself whenever it starts.
It never starts the stack: Start stays a deliberate operator action.

**Boot** and **shutdown** are the III runtime: the supervisor and its
boot-level entities (the configuration server `configuration_server`, the DDS
agent `micro_ros_agent`, the arming authority `arming_authority` and, in
`opti_track`, the pose relay `opti_track_pose_relay`). **Start** and **stop**
are the supervised ROS 2 stack.

### When

Once per daemon start, when the host has a provisioned aircraft profile:
`III_SYSTEM_PROFILE` in `/etc/iii/runtime.env` is `real`, `opti_track` or
`hil` (written by `iii host provision`). A daemon start is a power-on, a
daemon restart (`iii system daemon restart`, a crash), `iii deploy dev`,
`iii host provision` and `iii deploy missions`. Afterwards III is booted and
the stack is stopped: the configuration server, the agent and the arming
authority run (and the pose relay on `opti_track`, feeding PX4 once
calibrated), every managed node is unconfigured. Parameters can be adjusted
for the booted profile at once (the GUI, `iii config sync`): the always-on
configuration server takes every write ([Configuration
system](configuration-system.md), section 5.1). The boot opens a flight as a manual boot does.

| Profile | Host | Auto-boot |
| --- | --- | --- |
| `real`, `opti_track` | Pi | boots at every daemon start |
| `hil` | Pi | boots at every daemon start. The HIL coordinator (`./iii-dev hil start`, `restart` and `stop`) still shuts the Pi runtime down before it restarts the workstation simulation and boots it again afterwards, so simulator time never runs backwards under a booted runtime. Its stop leaves III held down until the next boot or a power cycle of the Pi (below). |
| `sim` | workstation devcontainer | never: the devcontainer has no `/etc/iii/runtime.env`; `iii system boot` boots as before (with its mission catalog preflight) |

The workstation half of split-host HIL talks to the Pi's Runtime API and runs
no daemon of its own, so it is unaffected.

Auto-boot does not run the PX4 parameter baseline check or the
disarmed-and-landed check that the Runtime API and the CLI apply to an
operator's boot: it only brings up the configuration server, the agent and the
arming authority, which
holds arming while a lifecycle command runs. `iii system start` still checks
the baseline (and the Runtime API the vehicle state) before the stack starts.

### The switch

```bash
iii system autoboot            # show it (also in `iii system status`)
iii system autoboot off
iii system autoboot on         # the default
```

It is kept on the Pi in `~/.local/state/iii/system-daemon/boot.json`
(`III_SYSTEM_STATE_DIR` overrides the directory), outside the deployed
workspace, so deployments never reset it. It takes effect at the next daemon
start; `off` also cancels a pending retry. A file that cannot be read leaves
auto-boot on and `iii system status` says why. With auto-boot off the daemon
behaves as before: nothing boots until `iii system boot`.

### The operator's shutdown holds until a power cycle

An explicit shutdown (`iii system shutdown`, the GUI's shutdown, the HIL
coordinator's stop) is recorded in the same file with the OS boot identity
(`/proc/sys/kernel/random/boot_id`, a new random id at every OS boot). Within
that OS boot it holds III down through every later daemon start (daemon
restarts, `iii deploy dev`, `iii host provision`, `iii deploy missions`) until
the next explicit boot (`iii system boot`, the GUI's boot or **Start aircraft
system**), which lifts it. `iii system status` shows the hold with its time and
reason. A cold full restart (`iii system restart --cold`) is not a shutdown and
leaves no hold.

A power cycle (an OS reboot) clears the hold. The first daemon start of a new
OS boot finds a hold with another boot id, clears it in the file, logs it in
the daemon's journal and then auto-boots as usual when the switch is on.
`iii system status` says so for the rest of that daemon start, for example
`Auto-boot: on - booted profile real at daemon start (attempt 1); shutdown hold
from an earlier power cycle cleared (shut down at 2026-12-08T10:00:00Z, iii
system shutdown)`, and the daemon's `autoboot` state carries it as
`cleared_shutdown`. The flight timeline gets a `shutdown_hold_cleared` event
(`cause: power_cycle`, the shutdown's time, reason and boot id) in the first
flight a boot opens after that: the auto-boot's or, with auto-boot off, the
next `iii system boot`'s (no flight is open while III is down).

A hold written before holds carried a boot id (no `boot_id` in the file's
`shutdown`) counts as one from an earlier power cycle and is cleared the same
way, with `recorded without a boot id` in the status. If the current boot id
cannot be read the hold is kept and the status says why. If the cleared hold
cannot be written back to the file, this daemon start proceeds without it and
the status says the file could not be written; the next daemon start clears it
again.

### Failure

A failed boot is logged in the daemon's journal and the open flight's
timeline (`auto_boot` events) and retried after 10 s and after 30 s: three
attempts in all. Then auto-boot stays `failed` with the last reason, shown by
`iii system status`, until the next daemon start or an explicit boot. An
explicit boot or shutdown meanwhile cancels the remaining attempts. A failed
boot leaves nothing behind (no services, supervisor or launch), so the next
attempt starts clean.

`iii system status` prints one line, for example
`Auto-boot: on - booted profile hil at daemon start (attempt 1)`; the daemon's
`ping`, `status` and `runtime_status` replies carry the full `autoboot` state
(`state`: `pending`, `booting`, `retry_wait`, `booted`, `failed`, `held`,
`off`, `not_provisioned` or `cancelled`).

### Commands that restart the daemon

Each announces the restart to the daemon first (kind `deploy` or
`provision`, the ground computer's user, host and command line), so the
daemon's stop line and the closing flight name who restarted it
([Flight data](flight-data.md), "Requests").

From right after their vehicle gate until the restart they hold arming through
the Runtime API (`POST /cli/arming/hold`, a lease renewed before every stage);
the restart ends the hold with the arming authority, and nothing holds arming
until III is booted again (arming audit D5). The command reports whether the
hold was placed (`arming hold: ...`; a warning when III was down and nothing
could hold).

`iii deploy dev`, `iii deploy missions` and `iii host provision` wait (up to
180 s) after their restart until the auto-boot has settled and report it:
booted (next: `iii system start`), held or off (reported, not a failure), or not
booted (the command fails with the reason; provisioning ends with a warning).
A provisioning run that defers a Wi-Fi switch does not wait; `iii system
status` shows the boot after reconnecting.

### Setup drift

The system daemon takes its environment and its Python code once, when it
starts. In the devcontainer its unit sources `setup/setup_dev.bash`, which
reads `.config/iii-dev.env`. On a Pi the unit reads `/etc/iii/runtime.env`.
Every process the daemon launches inherits that environment, and `iii system
boot`, `shutdown` and `start` do not change it. A daemon that was started
before a setup change keeps the old environment until it restarts. For
example, on 2026-12-12 a workstation daemon that started before the Python
debugger ports became opt-in (`III_PYTHON_DEBUG=1`, [Build and
environments](build-and-environments.md)) still gave `*_DEBUG_PORT` to every
managed process. The charger/gripper driver then ran under `debugpy` at 95 %
CPU. The same daemon also ran a `system_spec` from before the coarse
simulation clock remap. The Runtime API has the same behaviour.

When each process starts, it records a digest of every file that its
environment and code came from:

- the env files `/etc/iii/runtime.env`, `/etc/iii/opti_track.env`,
  `.config/iii-dev.env` and `.config/iii-opti-track.env` (a file that is
  created or removed later also counts);
- every file in `setup/`, when the environment came from a setup script
  (`WORKSPACE_DIR` is set). A Pi's units source no setup script, so they skip
  this;
- the source of every III Python module that the process loaded (any module
  file under the workspace, except files in its `.venv`).

The reference is the files on disk, not the caller's shell. A restarted unit
sources the files again, but a shell keeps whatever it sourced when it was
opened. The daemon's `ping`, `status` and `runtime_status` replies include
`setup_drift`, and so does the Runtime API's `/health`. `ping` and `status`
compare the files afresh; `runtime_status`, which the Runtime API polls
several times a second, reuses a comparison up to 5 s old. Its `state` is
`current` or `changed`, and it lists the changed inputs, the start time, and
the `*_DEBUG_PORT` variables that the process passes on. If a digest cannot be
taken, the state is `unknown` and nothing is restarted. The daemon logs a
warning once when its inputs change. Every flight records the daemon's state
at its open, with its environment and every process's command line
([Flight data](flight-data.md), "Runtime"), and `iii flight-data verify` warns
when a flight ran with a changed setup or debugger ports.

What the CLI does with a stale process (`changed`, or a process that runs
code from before this check and has no `setup_drift` field):

| Host | `iii system boot` | `iii system status`, `iii system start` |
| --- | --- | --- |
| development host or SIM (no provisioned profile) | If III is down, it restarts the daemon (`systemctl restart`, with the same in-flight check as `iii system daemon restart`) and then the Runtime API, waits up to 30 s for each to answer, and then boots. If III is booted, it does not restart anything: it prints the fix (`iii system shutdown`, then `iii system boot`) and continues. | Prints `System daemon setup: STALE - ...` or `Runtime API setup: STALE - ...`, with the changed files and the fix |
| provisioned Pi (`real`, `opti_track`, `hil`) | Reports it and boots. It never restarts anything. | Reports it, with the fix: `iii system daemon restart` or `iii api restart` while the aircraft is disarmed on the ground |

The CLI restarts automatically instead of refusing the boot. Nothing runs on
an idle daemon, the boot that follows launches every process from the
restarted daemon, and scripted boots (MCP, soak runners) do not need a manual
step. The CLI does not restart the daemon again if it is still stale after
the restart, for example because a file changed during the restart. The boot
goes ahead with a warning. If the in-flight check refuses the restart, or the
daemon does not answer within 30 s, the boot fails with the reason. A restart
ends a running live visualization (`iii viz`), as any daemon restart does.
Auto-boot and the shutdown hold do not change: a development host has
neither, and the CLI never restarts a provisioned Pi's daemon. On a Pi,
`iii deploy dev`, `iii deploy missions` and `iii host provision` always
restart the daemon and the Runtime API, so drift there means a file changed
by hand after the last restart.

`iii system status` also shows `Python debugger listeners: on (...)` while
the daemon passes on `*_DEBUG_PORT` variables because `III_PYTHON_DEBUG=1`.

## 9. Lifecycle progress: every operation step by step

Every lifecycle command is one operation in the system daemon, reported step
by step from the moment its request arrives until it ends: `iii system boot`,
`start`, `stop`, `restart` (warm and cold, whole or `--select-nodes`),
`shutdown`, `iii system service start|stop|restart`, an auto-boot attempt, and
the GUI's **Apply pending constants** (a cold restart and the confirmation of
the constants, one operation). The CLI, the GUI and the MCP tools show the
same operation, from one stream, so they cannot drift.

### What an operation shows

An operation has a title (`Restart (cold)`, `Start (tf, with dependencies)`,
`Auto-boot (real, attempt 1)`, `Apply pending constants`), who asked (`cli`,
`gui`, `auto-boot`; the full requester, user, host, pid and command line, is
in the daemon's log line and the flight's `system_request`, [Flight
data](flight-data.md) "Requests"), its state (`queued` behind another command, `running`,
`succeeded`, `failed` with the error), its elapsed time, warnings, and its
steps in phases:

| Phase | Steps |
| --- | --- |
| Shut down | every node's lifecycle shutdown (`finalized`), the node processes ending, each boot-level entity stopping, **Verify nothing III launched is left** (every leftover ended and named; a survivor of SIGKILL fails the shutdown), closing the flight record |
| Boot | opening the flight record, another III runtime in the ROS graph (`isolation`, failed and reported, the boot goes on), ending leftovers of an earlier run, preparing the launch graph and the supervisor, the node processes starting (`12 of 14 started`), each boot-level entity (configuration server, DDS agent, arming authority) starting and becoming ready |
| Stop | every node deactivating and cleaning up, each stack service stopping |
| Restart processes | each selected node's process replaced (`process 812 replaced by 1290`; `--cold --select-nodes`) |
| Start | each stack service starting and becoming ready, the boot-level entities' readiness, the node lifecycle services answering, every node configuring and activating, then **Verify the nodes** |
| Confirm | the constants read back and in force (Apply pending constants) |

A step is `pending`, `running` (what it does or waits for, and how long of its
deadline, for example `waiting for topic(s): /fmu/out/vehicle_status (12 s of
60 s)`), `done`, `skipped`, `waiting` or `failed`, with its own elapsed time.
Starting is never an error: a boot-level entity not ready when the boot ends is
`waiting` (the boot warns that `iii system start` waits for it), and a node is
`failed` only when its transition failed, its process exited, or a deadline
passed. **Verify the nodes** checks every node a start reported active: one
whose process exited meanwhile, or that is not ACTIVE (it deactivated itself),
is `failed`, never active; a degraded optional node is `failed` with its reason
and the start succeeds with a warning.

A boot waits up to `III_SYSTEM_BOOT_SETTLE_SEC` (20 s) for its node processes
to start and its boot-level entities to be ready, and reports each; it never
fails for a late one. A cold full restart whose start attempt finds a service
or a lifecycle service still coming up tries again until
`III_SYSTEM_FULL_RESTART_START_TIMEOUT_SEC` (240 s): each attempt is a phase of
its own (`Start (attempt 2)`) and the operation warns, not fails, on the first.

Every process the system manager launches, and every child of it, carries
`III_SUPERVISED_RUNTIME` (the runtime directory) and `III_SUPERVISED_ENTITY`
in its environment; the sweep finds them in `/proc` whether anything still
tracks them or not (a wrapped launch runs in a session of its own and outlived
a crashed wrapper, SIM 2026-12-10). A wrapper that exits has what it started
ended before its respawn. Each runtime needs its own `ROS_DOMAIN_ID` (and a
SIM its own `GZ_PARTITION`): on a shared domain one supervisor's lifecycle
requests reach the other's identically named nodes.

### Following it

- **CLI.** The lifecycle commands print the steps live on stderr while they
  run, and the result at the end:

  ```text
  Restart (cold) (requested from cli):
    [   0.4 s] Shut down: tf - running: shutting down
    [   1.1 s] Shut down: tf - done: finalized (0.7 s)
    ...
    [  14.2 s] Boot: DDS agent (micro_ros_agent) - running: waiting for topic(s): /fmu/out/vehicle_status (2 s of 60 s)
    [  15.9 s] Boot: DDS agent (micro_ros_agent) - done: ready (3.6 s)
    ...
  Restart (cold) succeeded in 48.2 s.
  ```

  A ground computer that routes the command to the Pi (`--host`, the stored
  host) streams these lines as they come. `iii system progress` shows the
  running (else the latest) operation, also one the GUI started, and
  `iii system progress --follow` follows it to its end; `iii system status`
  names it in one line and is answered at once, also while a command runs.
- **GUI.** The Runtime page shows the operation (`Lifecycle Operation`):
  every phase with its steps, their states, details and elapsed times, ticking
  live; every other page shows a banner while one runs, with **Show steps**.
  A reload finds a running operation again: it is part of the system state the
  GUI receives first. Lifecycle buttons wait while one runs.
- **MCP.** The `system` tool's results carry the CLI's step lines (stderr) and
  the operation as data (`lifecycle_operation`: state, error, warnings, failed
  steps, steps still coming up).

### The stream

The daemon keeps this daemon start's last 16 operations. `{"command":
"lifecycle_progress", "operation_id": <id, or omitted for the running or
latest one>, "since": <seq>, "wait_sec": <s>}` answers at once (a long poll of
at most 30 s for the next event); a lifecycle request may carry its own
`operation_id`, `title` and `source`, and its reply carries `operation_id`.
The Runtime API follows the daemon with that long poll and publishes each
snapshot in the system domain (`SystemDomainState.lifecycle_operation`) over
the GUI's WebSocket; `GET /cli/system/lifecycle` passes the long poll through
for a remote CLI, and a lifecycle command sent through the Runtime API is
named after its request id. An operation whose daemon stops answering for 5 s
while it runs is shown as failed (the daemon stopped or restarted during it),
never left running. The operation format is `iii.lifecycle-operation/v1`
(`iii_drone_contracts.lifecycle`); the text renderer is
`iii_drone_contracts.lifecycle_text`.

### Status while a command runs

`runtime_status` and `status` are answered at once, beside a running lifecycle
command. A boot used to hold the system manager's state lock and the daemon's
event loop while it opened the flight record and built the launch graph and
the supervisor, so `runtime_status` timed out after 2 s during every boot
(`runtime status unavailable: Timed out waiting for system daemon response to
'runtime_status' after 2.0s`, 2026-12-08); a status reply also read the
workspace's software version itself after each flight opened (seconds in a git
workspace). The boot now does that work in a worker thread and takes the lock
only to swap the new state in, and status replies use the last software
version read (`being read` until the first). A daemon service's status carries
`state` (`ready`, `starting` within its readiness deadline, `not_ready` past
it, `stopped`, `exited`) and `state_detail`; the CLI, the GUI and the MCP show
it, so a service that is still starting is never shown as `not running` or
`dead`.

### A transition that takes long: which component waits on what

The daemon's step shows that a node's transition is still running, not why.
The node says why in its own log (its `output.log` in the flight record, and
`/rosout`):

- The transition callbacks of the maneuver controller (configure, activate,
  deactivate, cleanup), the trajectory generator (activate, deactivate) and
  the mission executor (activate, deactivate) name the step they are in. One
  still running after 2 s (the mission executor's activate: 10 s, PX4 mode
  registration takes a few seconds) logs a WARN, again every 5 s: `ManeuverControllerNode::on_deactivate() has
  taken 4.0 s: waiting on step 'stopping the combined drone awareness handler
  (joins its odometry ingress thread)' for 3.9 s`; when it ends, an INFO gives
  its total. A fast transition logs nothing.
- A component that stops an executor thread of its own (the awareness
  handler's odometry ingress, the mission executor's odometry ingress, the
  overview providers' sensor ingress, the mode executor's Mission Exit
  monitor, the Custom Operation's odometry ingress, the flight recorder on a
  stop signal) logs a WARN after 1 s and every 5 s while it waits: `CombinedDroneAwarenessHandler:
  stopping: waited 1.0 s for its odometry ingress executor thread to leave
  spin() (spin() not yet entered or a callback on it not returned; cancel sent
  20 times)`.

Before N94 (2026-12-13) such a stop could wait forever. rclcpp's
`Executor::cancel()` (Jazzy, 28.1.x) is lost when it comes before the
executor's thread has entered `spin()`: a deactivate right after an activate,
with the CPUs busy, left the maneuver controller's `on_deactivate` (or the
process's exit) waiting on a thread that spun on. Every such stop now goes
through `iii_drone::utils::ExecutorThread` / `CancelUntilSpinEnds`
(`iii_drone_core/utils/executor_thread.hpp`), which sends the cancel again
every 50 ms until `spin()` has returned and then joins the thread. Supervision
deactivates and reactivates the maneuver controller on a warm restart
(`iii system restart --select-nodes maneuver_controller`) and on automatic
recovery (section 10), on every profile.

## 10. Automatic recovery

An entity that `iii system start` brought up and that goes down on its own is
brought back by the system daemon. On 2026-12-08 the cable camera's image
stream stalled while `usb_cam` stayed alive; its wrapper deactivated itself,
nothing reactivated it, the system health said ready for 18 minutes and the
mission selection was refused until the camera was restarted by hand. This
section is what happens now.

### What counts as down

The system manager (`recovery.py`, `RecoveryTracker`) takes three signals for
an entity it wants active; the most specific reason wins:

| Signal | Reason, for example |
| --- | --- |
| Its wrapper's process health (`/supervision/process_health`, below) | `topic /sensor/cable_camera/image_raw silent 3.4 s (limit 2 s), pid 4711 alive`, `exited with rc 1`, `killed by SIGKILL`, a failing `check_field` |
| Its process (a node, or a wrapper) exited; launch respawns it | `process killed by SIGKILL`, `process exited with rc 1` |
| Its node is not ACTIVE outside a lifecycle operation (lifecycle drift, transition events and the 8 s get_state sweep) | `lifecycle state inactive (per event 3 s ago), not active as wanted` |

Nothing counts while the operator stopped the entity, or while a lifecycle
operation runs.

A managed-node wrapper checks its process every `process_monitor_period_sec`
(the camera: every second, so a stall is seen within about 3 s).
`ManagedProcess.health()` gives `(ok, reason)`: an exit (`exited with rc N`,
`killed by SIGx`), a silent monitor topic with how long and the limit, or a
`check_field` that fails (a failing field evaluation is warned once per
process start). Before it deactivates itself the wrapper logs `Process health
check failed: <reason>` as an ERROR and publishes a
`diagnostic_msgs/DiagnosticStatus` (`ERROR`, name `/<namespace>/<node>`,
message the reason, values `wrapper_pid`, `process_pid`, `kind`:
`exited`, `killed`, `stalled`, `check_failed`) on `/supervision/process_health`
(reliable, transient local); after a successful activation it publishes `OK`.
The daemon ignores a sample of an earlier wrapper process.

### Recovery

Each entity has a `RestartPolicy` (`SystemEntitySpec.restart_policy`): the
first attempt 2 s after the fault, the delay doubling up to 30 s, at most 5
attempts in a row; a recovery that holds 60 s ends the episode. Launch's
respawn delay of the entity's process follows the same backoff (a crash loop
no longer respawns every 2 s forever). When no lifecycle command is queued or
running, the daemon runs each due attempt as a lifecycle operation of its own:
command `recover`, title `Automatic recovery (<entity>, attempt n of 5)`,
source `auto-recovery`. The CLI (`iii system status`, `--follow`), the GUI
(the operation banner) and the MCP show it like any other operation (section
9). An attempt waits for the entity's process (respawned by launch) and its
lifecycle services, reads the node's state again (an ACTIVE node with a live
process and no failing health report is recovered without a transition: the
observation that scheduled the attempt may be stale or wrong), brings it up
with its dependencies without bringing down the nodes that depend on it (they
kept running), and verifies it is ACTIVE with a live process. A managed-node
wrapper refuses a transition that is not valid in its current state (a WARN
and a failed transition) instead of exiting on rclpy's exception. The attempt holds no arming and is never refused in
flight (it restores what the operator started, like a selected-node start,
section 7.1; see the table below); a PX4 reboot waits for it like for any
lifecycle command.

An entity is `pending` (an attempt is scheduled), `recovering` (an attempt
runs), `failed` (5 attempts did not bring it back) or recovered (`ok`, listed
until it held 60 s). A failed entity stays down until the operator acts:

```bash
iii system restart --select-nodes cable_camera
```

Any operator start, stop, restart or shutdown resets the recovery of the
entities it acts on.

### What the operator sees

- **Health.** `/supervision/system_health` is republished every second while III is booted (and
  on every change). While an entity is down the system is never ready: its
  subsystem is `DEGRADED` with `recovering: <reason>; automatic recovery
  attempt 2 of 5 in 4 s`, or `ERROR` with `failed: <reason>; automatic recovery
  gave up after 5 of 5 attempts (...)`, and these reasons come first in
  `degraded_reasons` (then failing services, degraded entities, lifecycle
  drift). A failed entity, or a service that gave up or keeps failing, makes
  the system state `ERROR`. A required entity in recovery makes the system
  not active; an optional one (a capability) degrades it.
- **Status.** `recovery` in the daemon's `status` and `runtime_status`
  (`{entity: {state, reason, detail, attempt, max_attempts, next_attempt,
  next_attempt_in_s, last_result, ...}}`); `iii system status` prints a
  **Recovery** section with the reason, the attempt and the last result.
- **Missions.** A mission refused for a missing capability (selection or
  start) carries supervision's reason for each entity of that capability that
  is down, for example `mission inspection-production needs perception, which
  is not active (...); supervision: cable_camera: recovering: topic
  /sensor/cable_camera/image_raw silent 3.4 s (limit 2 s), pid 4711 alive;
  automatic recovery attempt 2 of 5 in 4 s`. Once the entity is ACTIVE the
  mission executor's capability monitor makes the capability available again
  by itself.
- **Timeline.** `recovery_scheduled`, `recovery_attempt`, `node_recovered`,
  `recovery_failed` in the open flight ([Flight data](flight-data.md)), and
  the same lines in the entity's log.
- **Journal.** The daemon writes each as a WARN line (`recovery_failed` as
  ERROR) with systemd's priority prefix, so `journalctl -u iii-system-daemon
  -p warning` lists them; daemon services' exits, restarts, recoveries and
  giving up are mirrored there too.

### Airborne safety

Automatic recovery also runs in flight. Every current entity is safe to
restart while airborne: restarting restores the node the operator started;
none commands the aircraft by being activated. What the crash itself did
(PX4 leaving an external mode whose node died, by its failsafe) is not
undone or repeated.

| Entity | Profiles | In flight, a restart ... |
| --- | --- | --- |
| `cable_camera` (usb_cam wrapper) | real | restarts the image stream; perception missions are refused until it is ACTIVE |
| `mmwave` | real | reopens the radar's serial ports and restarts its point cloud |
| `sim_assets` | sim | republishes the simulated cable world |
| `hough_transformer`, `pl_dir_computer`, `pl_mapper` | sim, real, hil | restart the perception pipeline from its live inputs |
| `powerline_overview_provider`, `pylon_overview_provider` | sim, real, hil | serve the stored overviews again |
| `charger_gripper` | sim, real, hil | starts with `COMMAND_UNKNOWN` and writes nothing to the board until the board's first valid status frame sets the commanded state (`GripperCommandState.msg`, the driver's `gripper_safety.py`; in sim the same driver against the simulated board): it never opens or closes the gripper by starting |
| `tf` (wrapper) | all | republishes the aircraft frames from PX4 odometry |
| `trajectory_generator`, `maneuver_controller` | all | come back idle; they follow a mode only once a mission or the operator engages one |
| `mission_executor` | all | registers its PX4 modes again and reloads the selected mission; it does not resume or start a mission |
| `custom_operation` (wrapper) | all | registers its mode again; no operation starts by itself |
| `configuration_server`, `micro_ros_agent`, `arming_authority` (boot-level) | all | restart as they always did (section 5); they never give up |
| `opti_track_pose_relay` (stack service) | opti_track | resumes forwarding motion-capture poses to PX4 |

A new entity must be added to this table, with the reason it is safe to
restart in flight, or given a `RestartPolicy` with `max_attempts=0` (never
recovered automatically).

