# Host Development Commands

`iii-dev` is the workspace-root command for SIM/HIL orchestration, container
access, and development tmux helpers. Install the [native `dev`
ground-computer profile](ground-computer-installation.md) first. The installed
`iii` command owns runtime, API, and recorder controls; the installed GC
launcher owns the web UI. PX4/Gazebo remains owned by the simulation launcher
and the ROS graph by the III daemon.

## Prerequisites

- Run commands from this checkout on the development host.
- Run `python3 scripts/install_gc.py --profile dev` on the host and put
  `~/.local/bin` on `PATH`.
- Docker must be installed and accessible to the current user.
- The workspace devcontainer must either exist or be creatable through the Dev
  Container CLI. `container up` uses an installed `devcontainer` executable and
  falls back to `npx --yes @devcontainers/cli`.
- X11/GPU access is established by the devcontainer configuration when Gazebo
  and QGroundControl are required. `.devcontainer/devcontainer.json` requests
  the NVIDIA container runtime; on a host without it (integrated Intel/AMD
  graphics) `container up` instead passes `/dev/dri` and renders through Mesa.
  Opening the workspace directly in VS Code does not apply this fallback, so on
  such a host create the container with `./iii-dev container up` first.

Container discovery uses the exact
`devcontainer.local_folder=<canonical-workspace-path>` label and rejects zero or
multiple running matches. Commands run as `iii` in `/home/iii/ws` after sourcing
`setup/setup_dev.bash`.

Every `iii-dev` command group supports `-h` and `--help` without contacting
Docker. Use `iii --help` for ordinary runtime commands.

## Normal Simulation Workflow

Start the complete rendered operator stack:

```bash
./iii-dev stack start
```

This starts the simulation without attaching, waits for PX4 and Gazebo
transport, boots and starts the daemon-owned III graph, starts and health-checks
the runtime API, and then starts ground control. It does not recreate an
already-running simulator or clear PX4 parameters.

Useful views:

```bash
./iii-dev stack status
./iii-dev sim attach
iii system attach
~/.local/share/iii/gc/workspace/scripts/workspace/iii_ground_control.sh logs
```

Stop all three ownership domains in reverse order:

```bash
./iii-dev stack stop
```

The supervision daemon remains systemd-owned and available after runtime
shutdown. The runtime API is stopped with the operator stack, and `stack stop`
does not stop the devcontainer.

## Explicit Operations

Container and configured shell access:

```bash
./iii-dev container status
./iii-dev container up
./iii-dev container down
./iii-dev shell
./iii-dev exec ros2 node list
```

`container down` stops the running devcontainer associated with this checkout.
It leaves other workspaces' containers alone and succeeds if this one is already stopped.

Simulation operations:

```bash
./iii-dev sim start
./iii-dev sim start --headless
./iii-dev sim restart
./iii-dev sim attach
./iii-dev sim status
./iii-dev sim stop
```

`sim restart` is deliberately destructive to the selected SITL instance: it
recreates the canonical simulation session and applies the simulation
launcher's PX4 parameter-reset policy. `sim start` is idempotent and does not
attach to tmux. `sim attach` never creates a missing session.

`sim stop` (`tools/simulation/launch_simulation_tools.sh --stop`, also the MCP
`simulation` tool's `stop`) then checks that this simulation's PX4 instance and
Gazebo server are gone. If one is still running 5 s after the stop, it names
each one (PID and command line) on stderr, prints `simulation_stop: incomplete`
and exits 3, so the MCP call fails. A PX4 of another Gazebo partition (the HIL
workstation launcher's) is not this simulation's and is left alone. Until
2026-12-12 the stop always exited 0, and a simulation it left running held the
ROS domain and Gazebo partition for the next run.

The native installed CLI checks this checkout's devcontainer identity and
routes runtime commands into it whenever no host is set: no `--host` and no
stored host (`iii host show`; `iii host clear` removes one). See
[the runtime host and its profile](ground-computer-installation.md#the-runtime-host-and-its-profile).
From a native shell:

```bash
iii system boot
iii system start
iii system status
iii system logs mission_executor --follow
iii system service restart micro_ros_agent
iii system shutdown
```

Inside the devcontainer, source `setup/setup_dev.bash`; `iii` then operates
on the local SIM runtime directly. The
separately systemd-owned Runtime API has explicit native controls:

```bash
iii api start
iii api status
iii api logs --follow
iii api restart
iii api stop
```

Every flight is recorded by itself (see [Flight data](flight-data.md)); in
SIM the flights land in the checkout's `flight-data/sim/`:

```bash
iii flight-data status
iii flight-data list
```

The installed web UI remains host-side:

```bash
iii gc start
iii gc status
iii gc stop
```

`iii gc` runs the installed launcher
(`~/.local/share/iii/gc/workspace/scripts/workspace/iii_ground_control.sh`),
which accepts the same actions.

`iii-dev system`, `api`, `gui`, and `rosbag` now print migration guidance and
exit without acting on the runtime. `iii-dev stack` composes the native CLI
and installed GUI launcher; it does not duplicate their command surfaces.

## Stack Variants

```bash
./iii-dev stack start --headless
./iii-dev stack start --recreate-sim
./iii-dev stack start --no-gui
./iii-dev stack attach system
./iii-dev stack attach sim
```

Mutating stack commands take a non-blocking workspace lock. Readiness waits are
bounded; override the simulation timeout when rebuilding PX4 takes longer:

```bash
III_DEV_SIM_READY_TIMEOUT_SEC=600 ./iii-dev stack start --recreate-sim
```

The wrapper performs no broad process sweeps. Shutdown and cleanup remain
scoped to the canonical GUI Compose project, III runtime, and simulation tmux
session/PX4 instance.
