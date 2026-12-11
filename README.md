# III-Drone ROS2 Workspace

Integrated ROS2 workspace for the III-Drone autonomous powerline robotics stack.

This repository is the system-integration layer that ties together core autonomy packages, PX4 interfaces, supervision, simulation, ground control tooling, and deployment workflows.

## What This Repo Is

- A top-level ROS2 workspace (`src/`) with multiple sub-repositories.
- The canonical integration environment used by the team.
- The place where boot/setup/tooling/dependency governance are managed.
- Intended for day-to-day development in VS Code using the provided devcontainer.

Core software remains modular in separate repos (core, interfaces, mission, supervision, etc.), while this repo owns integrated workflows.

## High-Level Architecture

The stack is organized into the following domains:

- `configuration`: parameter server, schema validation, runtime profile switching
- `supervision`: daemon-owned services plus dependency-aware lifecycle orchestration
- `perception`: camera/mmWave processing and powerline mapping
- `control`: trajectory generation and maneuver action servers
- `mission`: behavior-tree execution and PX4 mode integration
- `simulation`: Gazebo/PX4 simulation bridges and assets
- `ground control`: GUI + operator commands + live parameter interaction

## Repository Layout

- `src/`: ROS2 packages and submodules
  (`src/magnetic-charger-gripper-ros2` is the public charger/gripper driver,
  interfaces and simulated board; see
  [`docs/charger-gripper-safety.md`](docs/charger-gripper-safety.md) section 8)
- `setup/`: environment profiles (`dev`, `real`, `remote`) and runtime vars
- `scripts/`: categorized workspace tooling (`ci/`, `git/`, `remote/`, `workspace/`)
- `tools/`: CLI and operator tooling
- `deps/`: dependency lock files
- `docs/`: project architecture and engineering documentation

## Runtime Environments

Development uses the VS Code devcontainer as the reference OS-equivalent environment. Onboard runtime is native Linux: a systemd-managed III daemon owns ROS 2 launch processes and daemon-managed services. The devcontainer also runs the daemon through systemd.

- Dev container: `.devcontainer/devcontainer.json` using `Dockerfile.dev`
- Runtime/bootstrap reference: `Dockerfile`
- Cross-compilation container: `Dockerfile.cc`
- Entrypoints: `entrypoint_dev.sh`, `entrypoint_real.sh`, `entrypoint_cc.sh`

The workspace-owned [`deployment/`](deployment/) Ansible assets configure the
native Pi as an editable developer host. This workspace also owns the internal
daemon, launch graph, service model, and devcontainer behavior.

## Canonical Bringup Model

Team workflow is centered on the III CLI and the supervision daemon:

1. Load the correct environment profile from `setup/*.bash`.
2. Boot the runtime through III CLI (`iii system boot`).
3. The CLI starts `iii-system-daemon.service` through systemd if needed.
4. The daemon launches the canonical ROS 2 system graph for the selected profile and prepares daemon-managed services such as `micro_ros_agent`.
5. The CLI creates a tmux session from a separate tmux view specification.
6. Use `iii system start` / `stop` / `restart` / `status` for lifecycle-aware operations.
   On a provisioned Pi the daemon boots the runtime by itself whenever it starts (never the stack); see [auto-boot](docs/supervision-and-process-management.md#8-auto-boot).
7. Use `iii system service start|stop|restart <service_id>` for daemon-managed service operations.

The canonical runtime graph lives in `src/III-Drone-Supervision/iii_drone_supervision/system_spec.py`.
Direct unmanaged launch is still supported through:

```bash
ros2 launch iii_drone_supervision system.launch.py profile:=sim
```

The supervision daemon adds service control, process tracking, lifecycle orchestration, CLI integration, and derived tmux views on top of that graph.

## Quick Start (Development/Simulation)

From the host workspace root, the complete operator stack can be started and
managed without entering the devcontainer terminal:

```bash
python3 scripts/install_gc.py --profile dev
./iii-dev stack start
./iii-dev stack status
iii system attach
./iii-dev stack stop
```

See [`docs/host-development-commands.md`](docs/host-development-commands.md)
for individual simulation, III CLI, tmux, shell, and ground-control commands.
The [ground-computer install guide](docs/ground-computer-installation.md)
describes native workstation and field-laptop profiles and the pinned GUI/QGC
paths.

The underlying canonical commands remain available inside the devcontainer:

```bash
iii system boot
iii system attach
```

## Field Iteration

The Pi is an editable research host. Use ordinary Git workflow for collaboration
and deploy a local change directly when testing:

```bash
iii deploy dev --host <pi-host-or-ip> --build --restart
```

This path intentionally has no signed release, receiver, immutable slot, or
qualification gate. See [developer host provisioning](docs/host-provisioning.md).

## Dependency Governance

Submodule references are governed by a lock file:

- Lock file: `deps/submodule-lock.txt`
- Verify: `./scripts/git/verify_submodule_lock.sh`
- Update intentionally: `./scripts/git/update_submodule_lock.sh`

CI enforces lock consistency on PRs/pushes.

## Documentation

Start here for detailed technical documentation:

- [Workspace Docs Index](docs/README.md)
- [Domain Context Map](CONTEXT-MAP.md)
- [Agent Router](AGENTS.md)
- [Workspace Overview](docs/workspace-overview.md)
- [Runtime Launch And Node Graph](docs/runtime-launch-and-node-graph.md)
- [Supervision And Process Management](docs/supervision-and-process-management.md)
- [Dependency Governance](docs/dependency-governance.md)
- [Testing](docs/testing.md)
- [Repository Boundary Map](docs/repo-boundary-map.md)

## Status

This codebase was built in active research and is being hardened for multi-developer team use while continuing feature development.

That means ongoing priorities are:
- rapid test iteration
- transparent runtime operation
- preserving physical flight safety during testing

## License

MIT, see [LICENSE](LICENSE). The III-owned submodules carry the same licence; the
third-party and forked submodules keep their own.
