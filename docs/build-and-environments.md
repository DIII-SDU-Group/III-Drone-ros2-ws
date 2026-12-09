# Build and Environments

Development and field iteration use the same source tree.

The Core library defaults `III_DRONE_OPTIMIZE_CONTROL_KERNELS` to `ON`. In
GNU/Clang Debug builds it adds `-O2` only to the bounded trajectory planner
and kinematic stop translation units, keeping debug symbols and assertions
while reducing their execution cost. Other files and configurations retain
their normal build flags. Set
`-DIII_DRONE_OPTIMIZE_CONTROL_KERNELS=OFF` for source-level debugging of those
two kernels.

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
pin, paths, and runtime-target selection. The `dev`/`deploy` setting selects
computer capabilities; it does not change the onboard runtime profile.

For a Pi change, use:

```bash
iii deploy dev --host <pi-host-or-ip> --build --restart
```

On `real` and `opti_track` every deployment (also a `--path`-only sync) is
refused unless the aircraft is disarmed and landed and the SSH session to the
Pi runs over Ethernet; see the [vehicle gate](host-provisioning.md#vehicle-gate).

A deployment keeps the living parameters the Pi already has (`--parameters
keep`, the default). `--parameters defaults` sets them to this checkout's
tracked default after the restart, saving the replaced set as a snapshot; see
[the configuration system](configuration-system.md#71-living-parameters-and-the-tracked-default).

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
