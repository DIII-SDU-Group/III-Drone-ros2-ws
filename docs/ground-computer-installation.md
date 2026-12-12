# Ground-computer installation

The same checkout installs the operator interface, native `iii` command, and
QGroundControl on a Linux x86_64 workstation or field ground computer. Use the
`dev` install profile on the workstation that runs SIM and HIL. Use `deploy` on
the ground computer that controls an OptiTrack or real-aircraft runtime. These
are *computer install* profiles; `sim`, `hil`, `opti_track`, and `real` select
the *runtime* for an individual command.

Start from a checkout with its III submodules present. The installer is a
standalone script, not an `iii` subcommand:

```bash
git clone --recurse-submodules git@github.com:DIII-SDU-Group/III-Drone-ros2-ws.git iii-drone
cd iii-drone
./scripts/git/verify_submodule_lock.sh
python3 scripts/install_gc.py --profile dev --dry-run
python3 scripts/install_gc.py --profile dev
```

On the field ground computer, substitute `--profile deploy`. The script checks
Linux architecture, Python/venv, Docker and Compose, Git, curl, SSH, and the
user systemd manager before installation. It verifies the QGroundControl
download against the checkout pin. To reuse an already downloaded AppImage,
pass `--qgc-asset /path/to/QGroundControl.AppImage`; the same size and SHA256
checks still apply. The installer builds the GUI images but does not start the
UI, QGroundControl, a runtime, or a vehicle. It records the checkout revision,
dirty source hashes, installed paths, and profile in `install.json`. If source
inputs change while it runs, it refuses promotion. Rerunning the same profile
replaces the managed install, reusing every component that is still current
(see [Rerunning the installer](#rerunning-the-installer)). A recognized earlier `iii` entry point and
QGroundControl user unit are backed up under
`~/.local/share/iii/gc-migration-backups/`; unrelated files are never replaced.
An occupied install root without this installer's `install.json` ownership
record is rejected and left intact.

The installer also builds the ARM64 cross-builder image
`iii-arm64-cross-builder:p1` from the checkout's `Dockerfile.cc`, so the
computer can run `iii deploy dev --build` without the workstation. The image is
labelled with a hash of its inputs (`Dockerfile.cc`, `entrypoint_cc.sh`,
`cc_ws/`): an unchanged image is reused, a changed input rebuilds it. The first
build needs internet and takes a while; later deployments build offline.
Building it needs QEMU arm64 emulation registered on the host. If it is not,
the installer stops and says so; `--register-arm64-emulation` lets it register
emulation with a privileged Docker container (lasting until the next reboot),
or install `qemu-user-static` and `binfmt-support` with apt. The image is
built before the new install is promoted, so a failed build leaves the
previous install in place. `--skip-cross-builder` installs without it.

```bash
python3 scripts/install_gc.py --profile deploy --register-arm64-emulation
```

### Rerunning the installer

Rerun the installer after every `iii deploy dev`, so that the native `iii`
matches the CLI deployed to the Pi. A rerun skips each step whose result is
still current and prints one line per step, `done (up to date)` or `updated`,
with its duration, then a summary:

```text
[2/7] QGroundControl AppImage: done (up to date) in 0.0 s (5.0.8, recorded checksum, size and version match the pin)
[4/7] CLI venv (CLI and Contracts): updated in 1.6 s (CLI and Contracts reinstalled)
GC install finished in 3.4 s: 4 up to date, 2 updated (snapshot, venv)
```

`install.json` records a fingerprint for each step under `steps`. A step runs
again when its fingerprint differs, when its output is missing or broken, or
when there is no record (an install from before these records). Every
fingerprint includes the profile and a hash of the installer script, so a
changed installer redoes the steps.

| Step | Skipped when | Otherwise |
| --- | --- | --- |
| `qgroundcontrol` | The installed AppImage has the pinned size and is executable, and the size, modification time and SHA256 recorded for it match the pin. If the record does not match, the file's SHA256 is computed and checked against the pin. | Downloads it again, or copies it from `--qgc-asset`, and verifies it |
| Checkout snapshot | Never skipped. The few MB are always staged from the checkout and checked against its content hashes; the line says whether they changed. | |
| `venv` | `setup.py`, `setup.cfg`, `pyproject.toml`, `requirements.txt` and `MANIFEST.in` of the CLI and Contracts, the Python version and interpreter, and the CLI and Contracts sources are unchanged, and the venv is complete. The reused venv must still pass `iii --help`. | If only the CLI or Contracts sources changed, only those two packages are reinstalled (`pip --no-deps --no-build-isolation`, which needs no internet). Any other change, or a missing or broken venv, rebuilds the venv. |
| `gui-images` | The resolved `docker compose config` (including build arguments from the environment) and the snapshot content are unchanged, and Docker still has both images with the IDs recorded at build. | `docker compose build` |
| `cross-builder` | The image's input label matches `Dockerfile.cc`, `entrypoint_cc.sh` and `cc_ws/` (see above). | Builds the image |
| Host entry points | Never skipped. `~/.local/bin/iii`, the QGroundControl unit and `daemon-reload` are always written; the line says whether they changed. | |

The installer still stages and atomically promotes a complete install root. A
reused AppImage is hard-linked into it, and a reused venv is copied into it, so
a failed rerun leaves the previous install unchanged. `--force` redoes every
step. `--force-step <qgroundcontrol|venv|gui-images|cross-builder>`, which can
be repeated, redoes only the named steps. For example, `--force-step venv`
picks up newer releases of the venv's unpinned dependencies, which a reused
venv keeps. `--dry-run` shows the decisions that need no staging.

The default paths are:

| Component | Installed path |
| --- | --- |
| Native command | `~/.local/bin/iii` |
| Install manifest | `~/.local/share/iii/gc/install.json` |
| GUI launcher | `~/.local/share/iii/gc/workspace/scripts/workspace/iii_ground_control.sh` |
| QGroundControl | `~/.local/share/iii/gc/qgc/QGroundControl.AppImage` |
| QGroundControl user unit | `~/.config/systemd/user/iii-qgc.service` |
| GUI lifecycle logs | `flight-data/<profile>/logs/ground/<UTC date>/<UTC start>Z/` in the checkout (`latest` points to the newest) |

`III_GC_INSTALL_ROOT` changes the root under `~/.local/share/iii/gc` in this
table. The installed `iii` wrapper exports that root and clears a leaked
`PYTHONPATH`, so a shell sourced for ROS does not accidentally import checkout
modules into the native command. Ensure `~/.local/bin` is on `PATH`; a new
login shell normally picks it up. Verify with `iii --help` and `iii qgc status`.
If `iii deploy --help` still lists the older `stage`/`activate` deployment
commands, run `type -a iii` in that same shell. An earlier checkout on `PATH`
can shadow this install; use `~/.local/bin/iii` directly for the first
deployment, or source this checkout's `setup/setup_hil.bash` and run `hash -r`
before retrying.
QGroundControl is pinned by `deps/qgroundcontrol.json` to v5.0.8, upstream
commit `e0816c957602789200ae5ba0af45217f0f2f1db4`, and SHA256
`06969c67ef58ea063def0a8271447a1cc385438c4a7df36813315b4475146737`.
The same artifact is selected for SIM, HIL, OptiTrack, and real operations from
this checkout.

The installed GUI launcher uses its own content snapshot, so it does not need
the source checkout to remain at the same path. Put local GUI settings in
`~/.config/iii-ground-control.env`, then start it with `iii gc start`, which
runs the installed launcher and prints the GUI address
(`http://127.0.0.1:5173` unless `III_GC_FRONTEND_PORT` is set). `iii gc
status`, `iii gc logs`, `iii gc restart`, and `iii gc stop` do the rest; the
launcher itself accepts the same actions. An aircraft GUI profile (`real` or
`opti_track`) needs the expected runtime and system identity configured before
start; the launcher and the GUI proxy refuse an unpinned one. QGroundControl
is a separate native application managed with `iii qgc start|status|stop` and
its user service; starting the web UI never starts QGroundControl itself. For
real and OptiTrack flights it connects through the telemetry radio plugged into
the ground computer.

### Keeping the GUI's aircraft pin current

The GUI accepts only the aircraft whose live identity matches all three pins
in `~/.config/iii-ground-control.env` (`III_GC_ENV_FILE` selects another
file): `III_GC_EXPECTED_PROFILE`, `III_GC_EXPECTED_RUNTIME_ID` and
`III_GC_EXPECTED_SYSTEM_ID`. Re-provisioning the Pi with another profile
changes its live profile, so `iii host provision` run from this computer moves
the profile pin along. It does so only after a successful run for `real`,
`opti_track` or `hil`, and only when the file exists, pins one of those
profiles, and pins the runtime and system id that provisioning gives the Pi
(`iii-runtime` and `iii-drone`, from the checkout's `runtime.env.j2`). It
rewrites only the `III_GC_EXPECTED_PROFILE` line, atomically and with the
file's permissions kept. It never creates the file or changes the ids, and it
leaves a pin for another aircraft or for `sim` alone. A running GUI is then
restarted through the installed launcher (as `iii gc restart` does) so it
rereads the pin; if that fails, the result says to run `iii gc restart`. The
change is reported as a note:

```text
Notes:
  - Updated the ground-control GUI pin for this aircraft: III_GC_EXPECTED_PROFILE from 'opti_track' to 'real' in /home/operator/.config/iii-ground-control.env; its runtime and system id are unchanged. The running GUI was restarted to apply it. [III_GC_PIN_UPDATED]
```

`--dry-run` names the change without writing it. `iii gc start`, `iii gc
restart` and `iii gc status` compare the pins with the aircraft's live
`/identity`, read once with a 2 s timeout from the Runtime API at
this computer's stored host (`iii host set`) and `III_RUNTIME_API_PORT`
(default 8765); with no stored host they say so and compare nothing.
A mismatch ends the command with `OK WITH WARNINGS` and the exact fix, instead
of failing only later in the browser:

```text
Warnings:
  - The GUI will refuse the aircraft at iii.local: III_GC_EXPECTED_PROFILE is 'opti_track' but the aircraft reports 'real' (pinned in /home/operator/.config/iii-ground-control.env). If this is the intended aircraft, set III_GC_EXPECTED_PROFILE=real in /home/operator/.config/iii-ground-control.env and run 'iii gc restart', or rerun 'iii host provision --host iii.local --profile real' from this computer, which updates the profile pin. [III_GC_PIN_MISMATCH]
```

An aircraft that does not answer gets a note, not a failure. The GUI's own
refusal (`runtime target identity mismatch: ...`) also names the pin file and
the line to change. The identity check itself is unchanged: the GUI still
refuses any aircraft that differs from its pins. An installed ground computer
picks this behaviour up when the installer is rerun.

On a `dev` workstation, `./iii-dev sim start` launches the devcontainer SIM
and rendered workstation applications; `./iii-dev hil start` coordinates the
Pi HIL runtime and workstation SITL. Add `--headless` to either command to
skip desktop windows. The runtime itself stays in the devcontainer for SIM
and on the Pi for HIL.

### The runtime host and its profile

Every `iii` command that acts on a runtime host takes that host from, in order:

1. `--host <host>` on the command line, for that one command;
2. the host this computer stores, set with `iii host set <host>`;
3. nothing: runtime commands (`system`, `mission`, `config`, `flight-data`,
   `viz`, `payload`, `overview`, `api`) then act on the local runtime, the
   SIM devcontainer labeled for this checkout, and commands that need a Pi
   (`deploy`, `px4`, `opti-track`, `host inspect|provision|clock sync`)
   refuse and say that no host is set.

```bash
iii host set 10.42.0.15     # store the aircraft's host
iii host show               # the stored host, who set it and when
iii system status           # acts on 10.42.0.15
iii --host iii-wired.local system status   # another host, for this command only
iii host clear              # back to the local SIM devcontainer
```

The host is stored in `$XDG_CONFIG_HOME/iii/host.json` (by default
`~/.config/iii/host.json`). It changes only through `iii host set`,
`iii host clear` and a successful `iii host provision`, which stores the host
it provisioned. Shell variables such as `III_SSH_HOST` or a sourced
`setup/setup_field.bash` or `setup/setup_hil.bash` no longer select it.

The profile (`sim`, `hil`, `real`, `opti_track`) is never chosen per command:
it is chosen once, with `iii host provision --profile <profile>`, and every
other command reads the profile provisioned on the host as the truth. A routed
command reads `III_SYSTEM_PROFILE` from the Pi's `/etc/iii/runtime.env` in the
same SSH call that checks the Pi's CLI checkout, and sources that profile's
setup there (`setup_hil.bash`, `setup_real.bash` or `setup_opti_track.bash`);
the devcontainer is always `sim`. `iii host clock sync` and `iii flight-data`
read it from the Pi's Runtime API, `iii px4 inspect` from `runtime.env`,
`iii config` from the host's configuration server, else its Runtime API, and
`iii viz open` over SSH for the ground layers. A Pi with no provisioned profile
is refused with the provisioning command to run. The `--profile` options that
remain select data, not the runtime: which living parameter set `iii config`
reads or writes, and which PX4 baseline file `iii px4 param-baseline` applies
(it is checked against the provisioned profile when it goes through the Pi).

The ground-control GUI and every other ground-computer tool use the same
host. Its launcher reads the stored host at every start with the reader the
CLI uses (`src/III-Drone-Contracts/iii_drone_contracts/stored_host.py`) and
passes it to the proxy, which offers that host's Runtime API in the runtime
list (and takes mDNS answers only from it). The login page and the connected
bar name the host and where it came from, for example `Host: 10.42.0.15
(stored host, ~/.config/iii/host.json)`; with no stored host they say
`No host is set` and offer the local runtime (`http://127.0.0.1:8765`), and a
stored host file that cannot be used is named with the reason. `iii host
set`, `iii host clear` and `iii host provision` restart a running GUI so that
it follows the change. The GUI's companion clock sync runs
`iii host clock sync --host <stored host>`. The HIL workstation tools
(`setup/setup_hil.bash`, `tools/simulation/launch_hil_workstation.sh`,
`./iii-dev hil`, the HIL coordinator and smoke tests) take an explicit
`--host`, else the stored host, and refuse with `No HIL Pi host is set` without
one; none of them falls back to a built-in name such as `iii.local`. On the Pi
itself the HIL shell's runtime is `127.0.0.1`.

HIL keeps its split: the Pi provisioned as `hil` is the runtime host (store it
with `iii host set` or let `iii host provision --profile hil` store it), and
`./iii-dev hil start` runs PX4 SITL and Gazebo on the workstation. On a
workstation that stores a host, `./iii-dev stack|sim` commands that call the
native CLI refuse until `iii host clear`, so that SIM work never reaches the Pi.

The native `iii` checks the runtime host's CLI source identity against the
installed checkout before execution; a mismatch is refused (deploy the checkout
to the Pi with `iii deploy dev`). A `dev` install controls `sim` and `hil`
runtimes, a `deploy` install `real` and `opti_track` ones; a host provisioned
with another profile is refused, and a `deploy` install with no host set
refuses runtime commands, because it has no SIM devcontainer to act on.

Every refusal or failure of a command that used a host says which host it was
and where it came from (`--host` or the stored host, with its file), or that no
host is set; a routed command's summary names the profile as provisioned on the
host, for example `iii@10.42.0.15 (real as provisioned there; stored host)`.

In the OptiTrack lab the ground computer joins the lab Wi-Fi `OptiTrack_5G`,
where the provisioned Pi is also a Wi-Fi client; select the Pi as `iii.local`
or by its `192.168.10.x` address with `iii host set` or `--host`. For the GUI,
set `III_GC_EXPECTED_PROFILE=opti_track` with the aircraft's runtime and system
identity in `~/.config/iii-ground-control.env`. QGroundControl reaches the
flight controller over the telemetry radio connected to the ground computer,
not through the Pi. The [OptiTrack lab session checklist](opti-track-lab-session-checklist.md)
has the flight procedure.

### When `iii.local` does not resolve

mDNS does not always answer right after the Pi boots; in the lab the access
point was seen dropping multicast toward the ground computer while the Pi was
reachable. Every command that reaches the Pi by a `.local` name over SSH,
rsync, Ansible or its Runtime API (`iii deploy dev|status|missions`,
`iii host inspect|provision|clock sync`, `iii px4 inspect|param-baseline`,
`iii opti-track calibrate` and the routed runtime commands) therefore
remembers the IPv4 address the name resolves to. When the name does not
resolve, the command retries once after a short pause and then uses the
remembered address, printing one line:

```text
Note: iii.local did not resolve; using 192.168.10.71, its last known address.
```

SSH host-key checking stays strict: SSH connects to that address with
`HostKeyAlias=iii.local`, so the Pi must present the key already known for
`iii.local`; no `known_hosts` entry for the bare address is needed. Without a
remembered address the command is refused (`III_HOST_UNRESOLVED`); retry with
`iii host inspect --host iii.local` once the Pi answers, or pass the Pi's IPv4
address with `--host` (find it with the router or `nmap -p 22 <subnet>`; SSH
then checks the key recorded for that address). `iii flight-data` uses the
same fallback for its SSH, rsync and Runtime API calls. The record is
described in [Local Operation Records](local-record-registry.md).

On the workstation USB Ethernet cable the Pi also publishes `iii-wired.local`
(that link only, its one address `10.42.0.15`); `--host iii-wired.local` makes
a command take the cable. See
[Workstation link and `iii-wired.local`](host-provisioning.md#workstation-link-and-iii-wiredlocal).

When logged into the devcontainer or Pi, source its local `setup/` runtime
profile and run `iii` directly; there is no SSH hop from the runtime host to
itself. `iii-dev` remains the workstation helper for SIM/HIL orchestration,
container access, and simulation tmux sessions. The Pi CLI is installed by
`iii deploy dev` and uses the checked-out Pi workspace. Deploy it from the
same checkout before expecting native GC routing to pass its identity check.

## Aircraft clock synchronization

The Pi has no trusted real-time clock. On `real` and `opti_track` the runtime
API refuses arming and mission activation until the Pi's chrony reports
`Leap status: Normal` with an offset of at most 0.1 s. The Pi normally reaches
NTP itself: in the OptiTrack lab over the lab network's internet (the lab
gateway provides NAT). When an aircraft appears with an unsettled clock, the
installed GUI runs, once per appearance:

```bash
iii host clock sync --host iii.local \
  --confirm --non-interactive --json
```

Run the same command by hand when needed; `--dry-run` shows the plan without
contacting the aircraft. It runs on the ground computer and:

1. refuses (exit 20) unless the aircraft's runtime API reports the selected
   profile and live PX4 state showing the aircraft disarmed and landed;
   unknown, stale, or disputed state also refuses;
2. leaves a settled clock alone, and steps a Pi that already follows a time
   source but is too far off (`chronyc makestep`);
3. otherwise adds this ground computer, at the address the Pi sees for the SSH
   connection, as a runtime-only chrony source on the Pi
   (`sudo chronyc add server <address> iburst`, through the passwordless sudo
   that provisioning grants), then steps once it is selected;
4. exits 0 only when the clock is settled; otherwise it exits non-zero within
   40 s (the GUI stops it after 45 s) and prints one JSON result.

It never changes this ground computer's configuration, and nothing it adds to
the Pi survives a chrony restart. The ground-computer fallback needs chrony on
this computer serving the Pi, which Ubuntu's default `systemd-timesyncd` does
not do. Install `chrony`, then add to `/etc/chrony/chrony.conf`:

```text
# Serve the aircraft: lab Wi-Fi and the direct USB-Ethernet link.
allow 192.168.10.0/24
allow 10.42.0.0/24
# Keep serving without internet (field use).
local stratum 10
```

and run `sudo systemctl restart chrony`. Allow UDP 123 through any local
firewall. Use the Pi's IPv4 address with `--host` if SSH to `iii.local` uses
IPv6.

The installer and routing tests use staged files and fake Docker/SSH commands.
A successful dry run or unit test does not establish Pi deployment, rendered
window health, or physical flight readiness; verify each environment before
operating it.
