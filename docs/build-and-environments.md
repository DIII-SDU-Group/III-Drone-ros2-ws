# Build and Environments

Development and field iteration use the same source tree.

The Core library defaults `III_DRONE_OPTIMIZE_CONTROL_KERNELS` to `ON`. In
GNU/Clang Debug builds it adds `-O2` only to the bounded trajectory planner
and kinematic stop translation units, keeping debug symbols and assertions
while reducing their execution cost. Other files and configurations retain
their normal build flags. Set
`-DIII_DRONE_OPTIMIZE_CONTROL_KERNELS=OFF` for source-level debugging of those
two kernels.

The runtime (SIM, HIL and the Pi's cross-build) is a Debug build. Core,
Mission and Configuration also default `III_DRONE_OPTIMIZE_DEBUG` to `ON`: their GNU/Clang
Debug builds are compiled with `-O2 -fno-omit-frame-pointer
-ffp-contract=off`. Debug symbols and assertions (no `NDEBUG`) stay, frame
pointers keep `perf` profiles usable, and floating-point results stay those
of the unoptimized build (no fused multiply-add on the Pi's ARM64). At `-O0`
the nodes' own code (the rclcpp, Eigen and std templates they instantiate,
the executor, the adapters) cost about as much CPU as the DDS traffic they
handle; on 2026-12-14 the Pi's idle started stack took 42 % of its four
cores, led by the mission executor and the maneuver controller. Set
`-DIII_DRONE_OPTIMIZE_DEBUG=OFF` for source-level debugging at `-O0`.

| Environment | Role |
| --- | --- |
| Native workstation (`dev` GC install) | Installed GUI, pinned QGroundControl, and `iii` routing to SIM devcontainer or HIL Pi. |
| Workstation devcontainer | Build, test, simulation, and source editing. |
| Raspberry Pi | Editable `/home/iii/ws` workspace for real, OptiTrack, and HIL runs. |
| Field ground computer (`deploy` GC install) | Installed GUI, pinned QGroundControl, and `iii` routing to the selected Pi over SSH. |
| PX4 | Flight controller connected to the Pi over its dedicated Ethernet link. |

Install the native ground-computer components from this checkout with
`python3 scripts/install_gc.py --profile dev` on the workstation or
`--profile deploy` on a Linux x86_64 field computer. See the
[ground-computer guide](ground-computer-installation.md) for prerequisites,
pin and paths. The `dev`/`deploy` setting selects computer capabilities; it
does not change the onboard runtime profile.

Every command that acts on a Pi uses `--host`, else the host stored on this
computer with `iii host set <host>` (`iii host provision` stores the host it
provisions); with neither, runtime commands act on this checkout's SIM
devcontainer and Pi-only commands refuse. The runtime profile is chosen only
by `iii host provision --profile <profile>` and read from the Pi wherever a
command needs it; no command selects it
([the runtime host and its profile](ground-computer-installation.md#the-runtime-host-and-its-profile)).

For a Pi change, use:

```bash
iii host set <pi-host-or-ip>    # once per ground computer
iii deploy dev --build --restart
```

On `real` and `opti_track` every deployment (also a `--path`-only sync) is
refused unless the aircraft is disarmed and landed and the SSH session to the
Pi runs over Ethernet; see the [vehicle gate](host-provisioning.md#vehicle-gate).

Every deployment resets the mission selection stored on the Pi to the profile
default (stage `mission selection reset`, before the restart; [mission
selection](mission-and-behavior-layer.md#mission-selection)); a failed reset
fails the deployment, which still restarts.

Every deployment ends with the restart of the system daemon and the Runtime
API, after which the daemon boots III by itself on a provisioned Pi but never
starts the stack ([auto-boot](supervision-and-process-management.md#8-auto-boot)).
The deployment waits (up to 180 s) for that boot and reports it: booted with the
stack stopped (next: `iii system start`), held down by an earlier operator
shutdown in the same OS boot or auto-boot off (reported, next: `iii system
boot`), or not booted
with the reason, which fails the deployment.

A deployment keeps the living parameters the Pi already has (`--parameters
keep`, the default). `--parameters defaults` sets them to this checkout's
tracked default after the restart and the boot, saving the replaced set as a
snapshot; see
[the configuration system](configuration-system.md#71-living-parameters-and-the-tracked-default).
On `real` and `opti_track` a fresh vehicle reading decides how it runs. The
deployment waits, at most 45 s, for the DDS agent (`micro_ros_agent`, when III
is booted) to be ready and for a fresh armed/in-air reading through the Pi's
Runtime API, the source of the vehicle gate and of `iii config sync`; a
`[wait]` line names what it still waits for:

| Within 45 s | Parameter sync |
| --- | --- |
| a fresh disarmed-and-landed reading, the agent ready | runs without `--force` |
| a fresh armed or flying reading (also one that turns armed during the wait) | not run: the code is deployed, the parameters are not written; the result is a warning (`III_DEVELOPER_DEPLOY_PARAMETERS_BLOCKED`) naming the reading, next `iii config sync --mode defaults` once disarmed |
| no fresh reading (agent not up, PX4 silent, Runtime API not answering) | runs with `--force`, and the result says so (`III_DEVELOPER_DEPLOY_PARAMETERS_FORCED`: no fresh reading within 45 s; the deployment's own disarmed-and-landed check from its start time stands). `iii config sync --force` still refuses an aircraft reported armed or in flight |

45 s covers the restarted Runtime API reading PX4 (its baseline check allows
30 s to settle) and PX4's DDS client finding the restarted agent (about 10 s),
with margin, while a deployment that cannot read the vehicle stays short.
`hil` flies the simulated PX4: no reading is waited for and the sync runs
without `--force`.

`--build` runs the repository's pinned ARM64 cross-builder on the workstation,
including `px4_msgs` and the runtime packages, builds the Pi's Micro XRCE-DDS
agent against the pinned ARM64 Fast-DDS sysroot, then synchronizes the
resulting install tree to `/home/iii/ws/install` and restarts the existing
supervised runtime. The Pi is never used as a compiler. The cross-build is
cached in the workspace cache and is incremental on subsequent changes; the
builder image is `iii-arm64-cross-builder:p1` (override with
`III_CROSS_BUILDER_IMAGE` when needed). `scripts/install_gc.py` builds it as
part of the workstation and ground-computer install; see
[ground computer installation](ground-computer-installation.md). To build it
by hand from the workspace root (the ARM64 sysroot stage needs QEMU binfmt
support for arm64):

```bash
docker buildx build -f Dockerfile.cc --target cross-compiler \
  -t iii-arm64-cross-builder:p1 --load .
```

While it runs, `iii deploy dev --build` shows the cross-build's phase, the
packages done/total, the packages building now with their make/CMake
percentage, an estimate of the remaining time from earlier builds, a line per
finished package, and the failing package's log and first errors; the syncs
show rsync's files and bytes, and the run ends with the total time, packages
rebuilt vs up to date, and bytes synced. See the CLI README
(`tools/III-Drone-CLI/README.md`, "Direct aircraft loop"). The phase markers
come from `scripts/build/cross_compile_arm64.sh` ("Building Micro XRCE-DDS
Agent", "Relocating install metadata"); keep them when editing that script.

To cross-build without deploying (for example while the Pi is away or
flying), run:

```bash
iii deploy build [--parallel-workers N]
```

It is the same cross-build as `--build` (same script, image, CPU and memory
caps, output and ccache, Micro XRCE-DDS agent and progress) and changes only
the local `.cache/iii/arm64-cross`: no SSH, rsync, Pi contact, restart or
vehicle gate. It reports the packages rebuilt and up to date and the time
taken, or each failed package with its log; a later
`iii deploy dev --host <pi> --build` finds the packages up to date and only
synchronizes.

Mission specifications, behaviour trees and registrations need no build:
`iii deploy missions` regenerates and installs the mission catalog alone; see
[the mission layer](mission-and-behavior-layer.md#51-installing-missions-on-the-pi-without-a-build).

Without `--build`, this remains a source/config synchronization only. When
building, all current source components are included so an intentional dirty
change cannot be omitted from the matching install tree. Use `--path` to limit
the source synchronization, and `--dry-run` to preview the SSH/rsync and local
cross-build commands. There is no release packaging, signing, receiver, or
Pi-side build step in this developer workflow.

## Interface packages after an added or removed message

An incremental build of a ROS interface package after a `.msg`, `.srv` or
`.action` file was removed or added keeps generated code of the old set: after
the charger/gripper types left `iii_drone_interfaces` (2026-12-10) the rebuilt
package still exported the removed types and its Python type support failed to
load (`undefined symbol: iii_drone_interfaces__msg__gripper_command_state__convert_from_py`),
so every Python import of the package failed until a clean rebuild.

`scripts/build/clean_stale_interfaces.py` prevents it, and the workspace's
build paths run it before they build:

| Build path | Build and install bases |
| --- | --- |
| `iii deploy dev --build`, `iii deploy build` (`scripts/build/cross_compile_arm64.sh`) | `.cache/iii/arm64-cross/{build,install}`, merged install |
| `scripts/workspace/run_iii_test_suite.sh` (also the [local CI](local-ci.md)) | `build/`, `install/` |
| Devcontainer start (`.devcontainer/post_start.sh`) | `build/`, `install/` |

For each interface package under `src/` (a `package.xml` in the
`rosidl_interface_packages` group, third-party ones included; no package's
sources are changed) it compares the sorted list of its interface files with
the list recorded in `build/<pkg>/iii_interface_files.txt` at the last run, or,
for a build from before that record, with the interfaces rosidl generated
(`build/<pkg>/rosidl_adapter/<pkg>/`). When they differ it removes the
package's build directory and its installed files (`install/<pkg>`, or with a
merged install the files of its CMake install manifest) and says so; colcon then
builds the package from scratch and its dependents against it. A package that
was never built, or is up to date, is left alone.

When building by hand in the devcontainer, run it first:

```bash
python3 scripts/build/clean_stale_interfaces.py            # --dry-run reports only
colcon build --base-paths src --symlink-install ...
```

For other bases pass `--build-base`, `--install-base` and `--merge-install`
as given to colcon. Tests: `scripts/workspace/test_clean_stale_interfaces.py`;
its slow test builds a throwaway interface package, removes a message,
reproduces the failed import after an incremental build and shows the check
repairs it.

## Python debugger attach (SIM devcontainer)

`setup/setup_dev.bash` exports the debugger ports of
`setup/python_debug_ports.bash` (`CHARGER_GRIPPER_DEBUG_PORT`,
`<NAME>_DEBUG_PORT` for the managed-node wrappers) only when
`III_PYTHON_DEBUG=1`, for example in the git-ignored `.config/iii-dev.env`.
A process that finds its port starts a `debugpy` listener for the VS Code
attach configurations in `.vscode/launch.json`. The listener's tracing made
the charger/gripper driver use about three times its CPU in every SIM run, so
it is off unless asked for. The services read the profile when they start.
After a change, `iii system boot` restarts an idle daemon and Runtime API
whose setup is out of date, and `iii system status` reports it
([Supervision](supervision-and-process-management.md), "Setup drift"). The Pi
profiles never export the ports.
