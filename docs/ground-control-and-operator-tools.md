# Ground Control And Operator Tools

Ground control installs on a normal Linux x86_64 workstation or field laptop.
[Install it from the same checkout](ground-computer-installation.md) with the
standalone `scripts/install_gc.py` script. That install supplies the GUI,
checkout-pinned QGroundControl v5.0.8, and a native `iii` command. QGroundControl
communicates directly with PX4. Native `iii` routes runtime commands to the
Pi stored on this computer (`iii host set <host>`; `--host` for one command)
over SSH, or with no stored host to the matching SIM devcontainer; the
Pi/runtime CLI then uses its local daemon and Runtime API. The GUI acts on the
same stored host: its login page and connected bar show `Host: <host> (stored
host, <file>)`, or `No host is set` with the local runtime offered
([the runtime host and its profile](ground-computer-installation.md#the-runtime-host-and-its-profile)).

There is no receiver gateway, signed field bundle, trusted-signer store, release
cache, or special deployment account. The normal development loop is:

```bash
python3 scripts/install_gc.py --profile deploy
iii host set iii.local     # once: the aircraft's host (or its IPv4 address)
iii deploy dev --build --restart
iii gc start   # GUI at http://127.0.0.1:5173
iii host inspect
iii px4 inspect
```

The install builds the GUI images tagged with its profile (`:deploy`, `:dev`)
and records that tag in its `install.json` (`gui_image_tag`); the installed
launcher (`iii gc start|restart`) always starts Compose with that tag, so the
GUI runs what the last install built after the next `iii gc restart`. Only a
launcher run straight from a source checkout uses the Compose default
`:workspace`.

For a fresh Pi, run `iii host provision --host iii.local` after it has network
access and a normal `iii` login. Use QGroundControl directly for PX4 firmware
and calibration work. The CLI's PX4 commands inspect the Pi's link to PX4
(`iii px4 inspect`), apply a profile's parameter baseline
(`iii px4 param-baseline`); PX4's flight logs arrive with the flight data (`iii flight-data`).

## Lifecycle operations step by step

Boot, start, stop, restart (warm and cold), shutdown, a node's or a service's
restart and **Apply pending constants** show their progress live, from the
GUI and from the CLI alike: the Runtime page's **Lifecycle Operation** lists
every step (shutting entities down, the DDS agent, the configuration server
and the arming authority starting and becoming ready, each node and its
lifecycle state, the final check) with its state, what it waits for and its
elapsed time; every other page shows a banner while one runs. A reload of the
GUI finds the running operation again. The CLI prints the same steps while a
lifecycle command runs (also routed to the Pi), and `iii system progress
--follow` follows one the GUI started. A step still starting is never shown as
an error; only a failed transition, an exited process or a passed deadline
is. See [Supervision and process management](supervision-and-process-management.md),
section 9.

## Charger gripper (`iii payload gripper`)

The magnetic charger gripper holds a perched aircraft on the power line while
it hangs disarmed. The rules, where each is enforced and the aircraft's bench
test are in [Charger/Gripper Safety](charger-gripper-safety.md). The CLI
commands run on the runtime host beside the charger/gripper node; from this
computer they are routed there like `iii system`: to `--host`, else the stored
host (`iii host set`), with the profile provisioned on it.

- Purpose: send the gripper CLOSE (arm), an OPEN through the node's in-flight
  gate, or, on the bench only, one OPEN past that gate.
- Profiles: those that run a charger/gripper node: `real` (the board) and
  `sim`/`hil` (the simulated node).
- Authority: `close` and `open` are the operator's. Here `open` meets the
  node's gate; the GUI's Payload page sends Open and Close as the operator's
  override, which skips it (see the safety document). `open --bench` is the
  bench test conductor's decision alone; agents, the GUI, the MCP and the
  Runtime API cannot send it.

Read-only preflight (the Payload page shows the same state), on the Pi stored
as this computer's host (`iii host set <pi>`; `--host <pi>` for one command):

```bash
iii system status
```

```bash
iii flight-data status
```

Commands:

```bash
iii payload gripper close
```

Sends CLOSE, which the node always accepts: the magnetic gripper is armed and
latches when a conducting cable enters; the board keeps reporting OPEN until
then (GUI: Armed (waiting for cable), then Closed (latched)).

```bash
iii payload gripper open
```

Sends OPEN through the node's gate. The node refuses it (exit 20, `REFUSED`
with its reason) unless the board already reports OPEN or PX4 reports the
aircraft armed and airborne with upward thrust. A board link that is down
answers `ERROR` (exit 30). Nothing else is tried after a refusal.

```bash
iii payload gripper open --bench
```

The bench override sends exactly one OPEN to a gripper whose aircraft is
**disarmed on a stand on the ground, propellers off, latched on a test
conductor, and held by a person**. If the aircraft hangs on a cable it falls.

- It needs an operator at a terminal. It is refused (exit 20,
  `III_PAYLOAD_BENCH_NOT_INTERACTIVE`, nothing sent) with `--json`,
  `--non-interactive`, `--confirm`/`--yes`, a standard input that is not a
  terminal, or from an agent tool (`III_AGENT_TOOL`, set by the MCP). There
  is no `--dry-run`.
- On the runtime host it first checks, and refuses with each failed reason
  (exit 20, `III_PAYLOAD_BENCH_REFUSED`, nothing sent): PX4 disarmed and
  landed (fresh, agreed; the Runtime API's `GET /cli/vehicle/status`);
  Core's awareness fresh and on the ground; no mission and no cable mission
  mode (`reach_cable`, `cable_charging`, `leave_cable`) active or running its
  tree (`/mission/status`, fresh); the open flight has no cut hold, mission or
  custom operation (`GET /cli/flight-data/status`); and the flight-data
  timelines of the open flight and up to 49 flights before it show no cable
  landing (the gripper latching while armed or in air) since the last
  disarm with the gripper open. A history that cannot be read, or that has no
  such disarm, is refused too.
- It then prints a `BENCH OVERRIDE` warning, the checks, and the service's
  confirmation sentence, `BENCH OPEN: the aircraft is disarmed on the
  ground`, which the operator types exactly (anything else cancels, exit
  130). It repeats every check and calls `/payload/charger_gripper/bench_open`
  once, with the operator's `user@host`. The node checks again and logs the
  request; the CLI logs a `BENCH OVERRIDE` warning to `/rosout`.
- Success evidence: `III_PAYLOAD_BENCH_OPENED` (exit 0), then within about
  2.5 s the board reports OPEN (Payload page: Open). A node refusal is
  `III_PAYLOAD_BENCH_NODE_REFUSED` with its reason.
- Stop conditions: any refusal: do not retry with a changed setup until the
  named reason is understood. If the board does not report OPEN, the node
  commands CLOSE again; check the board before retrying. One run is one
  OPEN; nothing stays overridden.

## Flight data

Every flight's rosbag, III logs and PX4 log(s) are kept together in one
record per flight, written on the Pi as it happens and pulled to this
computer: see [Flight data](flight-data.md) for the design. A flight runs from
III boot, or the previous flight's end, until the aircraft is disarmed with no
mission running (and not perched on a cable); flights without a takeoff are
kept but marked "not flown".

```bash
iii flight-data status
```
```bash
iii flight-data list
```
```bash
iii flight-data pull --latest
```

- `status`: the open flight, recording, PX4 link, PX4 logs (still on PX4,
  missing, the download in progress with file, progress and time left,
  whether arming is refused, PX4's SD card and the rotation warning), storage.
- `list`: one line per flight: length, flown or not, airborne time, missions,
  PX4 logs (pulled, on PX4, missing), size, and whether it is here.
- `info [flight]`: the record and its timeline as segments (ground before the
  first arm, airborne stretches, mission runs, custom operations, PX4 logs);
  the newest flown flight by default.
- `pull`: first has the Pi download the selected flights' PX4 logs from PX4
  (refused, and nothing copied, unless the aircraft is disarmed and landed;
  `--skip-px4-download` copies without them), then copies closed flights to
  the same path under `flight-data/` here; `--latest` the newest flown
  flight, `--all` every closed flight (the end of the day), `--since`,
  `--repull`, `--dest`. It ends with a report: one line per part of each
  flight (rosbag, III logs, each PX4 log), OK or WARN, and a warning result
  when anything is missing or cut off.
- `clear`: deletes flights on the Pi after one confirmation that names every
  flight not complete here; never the open flight. `--not-flown` only those.

III keeps running after a flight. At each cut the system daemon only lists
PX4's logs and the flight names its log(s) "on PX4"; PX4's SD card keeps them
until `iii flight-data pull` downloads them (about 850 kB/s over the Pi's
Ethernet link to PX4; `pull --all` at the end of the day). While a download
runs, III's PX4 arming check refuses arming ("PX4 log download in progress";
QGC may show only a generic arming-check failure), and `iii system
boot|start|restart|shutdown`, `iii deploy dev|missions`, `iii host
provision`, `iii px4 param-baseline` and a mission start wait for it with a
message. `iii flight-data status` warns when PX4's log rotation
(`SDLOG_DIRS_MAX`, SD card free space) may delete logs still on PX4. The Pi keeps whole flights within
40 GB and at least 15 GB free (`III_FLIGHT_DATA_MAX_BYTES`,
`III_FLIGHT_DATA_MIN_FREE_BYTES` in `/etc/iii/runtime.env`) by deleting only
flights a pull has copied; flights not pulled are kept with a storage warning,
and below 2 GB free (`III_FLIGHT_DATA_HARD_FLOOR_BYTES`) recording stops.

- Log dates and names are PX4's clock, in UTC (PX4 has no time zone;
  `SDLOG_UTC_OFFSET` is 0), and the CLI shows them in UTC. With a GPS fix PX4
  takes the time from GPS. Without one, PX4 restores the time saved at its last
  power-off, so its clock falls behind by every power-off; the Runtime API on
  the Pi therefore sets PX4's clock from the Pi (see below).

### PX4 clock without GPS

On the `real` and `opti_track` profiles the Runtime API keeps PX4's real-time
clock on UTC when PX4 has no GPS time. Every 30 s (5 s after connecting) it
reads PX4's clock with `date -u` in the PX4 shell, and sets it with
`date -u -s` only when all of these hold: PX4 reports no GPS fix (with a fix
GPS owns the clock), the Pi's clock is synchronized (chrony settled), the
aircraft is disarmed, and PX4 is off by at least 5 s, the threshold PX4's own
GPS driver uses. Both sources are UTC, so a GPS fix arriving at the same moment
agrees within a second and neither undoes the other. It never touches PX4's
monotonic timestamps or the uXRCE-DDS time synchronization. The state is in the
vehicle status (`command_transport.px4_clock`), and each correction is an
operator event (`px4_clock`).

No command here arms the vehicle or controls motors. Validate the selected
simulation, OptiTrack, HIL, or field setup separately before flight.
