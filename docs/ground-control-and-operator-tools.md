# Ground Control And Operator Tools

Ground control installs on a normal Linux x86_64 workstation or field laptop.
[Install it from the same checkout](ground-computer-installation.md) with the
standalone `scripts/install_gc.py` script. That install supplies the GUI,
checkout-pinned QGroundControl v5.0.8, and a native `iii` command. QGroundControl
communicates directly with PX4. Native `iii` routes runtime commands to the
matching SIM devcontainer or a selected Pi over SSH; the Pi/runtime CLI then
uses its local daemon and Runtime API.

There is no receiver gateway, signed field bundle, trusted-signer store, release
cache, or special deployment account. The normal development loop is:

```bash
python3 scripts/install_gc.py --profile deploy
source setup/setup_field.bash
iii deploy dev --host iii.local --build --restart
iii gc start   # GUI at http://127.0.0.1:5173
iii host inspect --host iii.local
iii px4 inspect --host iii.local
```

For a fresh Pi, run `iii host provision --host iii.local` after it has network
access and a normal `iii` login. Use QGroundControl directly for PX4 firmware
and calibration work. The CLI's PX4 commands inspect the Pi's link to PX4
(`iii px4 inspect`), apply a profile's parameter baseline
(`iii px4 param-baseline`), and copy flight logs (`iii px4 log`).

## PX4 flight logs

PX4 closes its flight log at disarm (`SDLOG_MODE` 1). The Runtime API on the
Pi stages PX4's logs by itself, over the Pi's Ethernet link to PX4 (about
850 kB/s, a 30 MB log in about 35 s; the telemetry radio manages a few kB/s),
into the Pi's flight data tree,
`flight-data/<profile>/px4-logs/<UTC date>/<UTC start>Z.ulg` (see
[Flight data](#flight-data)):

- the log PX4 has just closed, a few seconds after each disarm;
- then, newest first, every older closed log PX4 still holds that is not
  staged yet (back sync), for example from flights while the runtime was down.

A log recorded while this runtime was connected goes under the runtime's
profile. An older one goes under the profile whose flight recordings started
during the log, or under `unknown` when there are none or they disagree;
undated logs go to `unknown/px4-logs/undated/`. Staging only runs while
disarmed: arming cancels the download in progress, which resumes after the
next disarm. The GUI's Flight data page shows what it is doing.

```bash
iii px4 log list --host iii.local
```
```bash
iii px4 log pull --host iii.local
```

- `list` shows the staged logs by date, with their size and whether they are
  already on this computer; a log still being staged shows as such.
- `pull` copies every staged log not here yet to the same path under
  `flight-data/` in the workspace. `--latest` and `--since YYYY-MM-DD` narrow
  the selection, `--repull` copies a log again, `--dest DIR` mirrors into
  `DIR`. It never talks to PX4, so it works while the runtime flies.
- Log dates and names are PX4's clock, in UTC (PX4 has no time zone;
  `SDLOG_UTC_OFFSET` is 0), and `list` shows them in UTC. With a GPS fix PX4
  takes the time from GPS. Without one, PX4 restores the time saved at its last
  power-off, so its clock falls behind by every power-off; the Runtime API on
  the Pi therefore sets PX4's clock from the Pi (see below). `list` adds a note
  when PX4's clock is still off.

## Rosbags

Recording is automatic, like a flight log: while III runs, the flight recorder
(the `rosbag_recorder` node) records every flight by itself. There is nothing
to start or stop, from the GUI, the CLI or a behaviour tree.

- It starts when the aircraft becomes airborne, or at once when the runtime
  starts with the aircraft already in flight. Arming alone does not start it.
- Each flight is split into segments, one recording each: `manual` flight, a
  mission (named by its catalog id, for example `opti-track-hover`, recorded
  from mission start to mission end even on the ground), and
  `custom-operation`. At each change the new recording opens before the old
  one closes, so there is no gap (about a second of overlap).
- It stops once the aircraft has been landed for 2 s with no mission or custom
  operation active.
- The topics come from the profile's manifest in the Mission package
  (`config/recording/<profile>.yaml`: all topics without images on `real`,
  `hil` and `sim`, a curated list on `opti_track`), plus the mission's
  `recording_topics:` during a mission segment.

The recorder writes straight into the Pi's flight data tree,
`flight-data/<profile>/rosbags/<UTC date>/<segment>/<UTC start>Z/`. A
recording is named by that path below `rosbags/`, for example
`2026-12-01/opti-track-hover/2026-12-01_14-15-02Z`, or by its last part
alone. Next to the bag, `segment.yaml` records the segment, the mission,
the flight it belongs to, and why the recording started and ended.

```bash
iii --runtime-target opti_track --host iii.local rosbag status
```
```bash
iii --runtime-target opti_track --host iii.local rosbag list
```
```bash
iii --runtime-target opti_track --host iii.local rosbag pull --latest
```

- `status` shows whether the recorder is recording, which segment, since when
  and why, the flight, whether the aircraft is airborne or in a mission or
  custom operation, the topic count, size, free space, and any recorder error.
  The Runtime API preflight has a matching advisory item, "Flight recorder".
- `list` shows the recordings flight by flight (a blank line between flights):
  segment, length, size, state (`finished`, `recording`, or `incomplete` when
  it was cut off), why it ended, and whether it is already on this computer.
  `--segment manual|custom-operation|<mission id>` (repeatable) and
  `--since YYYY-MM-DD` narrow it.
- `info <name>` shows one recording: segment, flight, why it started and ended,
  length, size, and messages and rate per topic.
- `pull` copies every finished recording not on this computer yet to the same
  path under `flight-data/` in the workspace. `--latest` takes
  every segment of the newest flight; `--name NAME` (repeatable), `--segment`
  and `--since` narrow it, `--repull` and `--dest DIR` as for PX4 logs. It
  shows progress, keeps a copy only when every file matches the Pi's, and
  never deletes anything on the Pi. A recording still in progress is not
  pulled.
- `delete <name>...` and `clear` (every finished recording, or those matching
  `--segment`, `--since` and `--before`) delete recordings on the Pi. They
  first list what they would delete and warn by name about every recording not
  on this computer yet, then ask; `--yes` skips the question. The active
  recording is never deleted.

The Pi's recorder deletes the oldest finished recordings once they exceed
10 GB (`/mission/rosbag_recorder/retention_max_bytes`), always keeping the
newest one, so pull after each session.

## Flight data

Everything a flight leaves behind is kept in one tree, the same on the
runtime host and on the ground computer: `flight-data/` in the workspace
(`/home/iii/ws/flight-data` on the Pi). Git ignores it apart from its own
`.gitignore`, and `iii deploy dev` never touches it. The first level is the
runtime profile (`sim`, `hil`, `opti_track`, `real`), taken from the runtime
itself, so data from different profiles never mixes:

- `flight-data/<profile>/rosbags/<UTC date>/<segment>/<UTC start>Z/`: the
  flight recorder writes here;
- `flight-data/<profile>/px4-logs/<UTC date>/<UTC start>Z.ulg`: the Runtime
  API stages PX4's logs here (see [PX4 flight logs](#px4-flight-logs));
  logs it cannot attribute go to `flight-data/unknown/px4-logs/`;
- `flight-data/<profile>/logs/<UTC date>/<UTC start>Z/`: one folder per III
  system run (a session, from system start to stop), see
  [Session logs](#session-logs);
- `flight-data/<profile>/logs/ground/<UTC date>/<UTC start>Z/`: on the ground
  computer only, its own GUI and ground-control logs.

`iii rosbag pull`, `iii px4 log pull` and `iii logs pull` copy files to the
same path here, so the ground computer holds a mirror of the Pi's tree.
`iii flight-data` handles all three together:

```bash
iii --runtime-target opti_track --host iii.local flight-data list
```
```bash
iii --runtime-target opti_track --host iii.local flight-data pull --latest
```

- `list` counts the recordings, staged PX4 logs and sessions on the Pi per
  profile, what is not here yet, and names the newest flight with its
  recordings, its PX4 log and its session.
- `pull` mirrors all of it; `--latest` only the newest flight: its recordings
  (every segment), its PX4 log and the session that flew it. `--since`,
  `--repull` and `--dest` as for the single commands.
- `clear` deletes the Pi's flight data (or `--since`/`--before` a date) after
  one confirmation that names everything not on this computer yet; the active
  recording and session are never deleted. In SIM the devcontainer's
workspace is the checkout itself, so SIM data lands directly in
`flight-data/sim/`.

## Session logs

Each III system run logs into its own session folder on the Pi,
`flight-data/<profile>/logs/<UTC date>/<UTC start>Z/`:

- `session.yaml`: profile, start, end and why (an operator stop, or the
  automatic stop after disarm); a session without an end was cut off, for
  example by a power loss;
- one folder per node with `process.log` (every run of the node in the
  session), `current.log` (the current run) and `ros/` (ROS's own log files);
- `journal/`: the Runtime API's and the system daemon's journal, copied about
  every 30 s while the session runs, so a power cut loses at most that much;
- `flights.txt`: the flights recorded in the session; every recording's
  `segment.yaml` names its session in turn.

The Pi keeps the newest sessions up to 2 GB in all and deletes the oldest
beyond that, never the active one.

```bash
iii --runtime-target opti_track --host iii.local logs list
```
```bash
iii --runtime-target opti_track --host iii.local logs pull --latest
```

`list`, `info <session>`, `pull`, `delete` and `clear` work like their
`iii rosbag` counterparts. The active session can be pulled too, as a snapshot;
a later pull brings the rest.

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
