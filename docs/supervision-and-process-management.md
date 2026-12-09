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
- respawn policy

For each daemon-managed service it defines:

- stable `service_id`
- command factory
- profile membership
- `scope`: `boot` (a boot-level entity) or `start` (a stack service)
- restart policy (`restart_delay_sec`, `restart_backoff_max_sec`,
  `health_restart_after_sec`)
- readiness topic checks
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

`micro_ros_agent` and `arming_authority` are boot-level entities: supervised
processes (not lifecycle wrappers) that run whenever III is booted. `iii
system boot` starts them, `iii system shutdown` stops them, and `iii system
start`, `stop` and warm `restart` leave them alone unless named in
`--select-nodes`. An exit restarts them with a bounded backoff (2 s doubling
up to 30 s for quick exits); the arming authority is also restarted when its
status heartbeat stays away for 10 s. Each exit and restart is logged and
noted in the open flight's timeline. They can still be controlled by hand:

```bash
iii system service start micro_ros_agent
iii system service stop micro_ros_agent
iii system service restart micro_ros_agent
```

The agent's readiness is based on FMU topic heartbeats, so the process can be
alive while PX4 is unavailable; `iii system start` waits for it. See
[Runtime launch and node graph](runtime-launch-and-node-graph.md), sections
2.3 (boot-level entities), 7 (arming authority) and 8 (managed parameters).

## 6. System-Level Effect

The supervision layer turns the canonical launch graph into a managed, dependency-aware runtime.

Without it, startup sequencing and error recovery would become manual and fragile.

## 7. Practical Bringup Semantics

Workflow:

1. `iii system boot`
   - starts `iii-system-daemon.service` through systemd if needed
   - boots the canonical launch graph for the selected profile
   - starts the boot-level entities (`micro_ros_agent`, `arming_authority`)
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
   - waits for the services the nodes depend on (the agent's readiness)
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
