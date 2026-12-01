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

`iii px4 log` copies PX4's flight logs through the aircraft's Pi, with no USB
cable: PX4 sends them to the Pi over the Ethernet link (about 850 kB/s, a 30 MB
log in about 35 s; the telemetry radio manages a few kB/s), and the Pi passes
them on over Wi-Fi.

```bash
iii px4 log list --host iii.local
```
```bash
iii px4 log pull --host iii.local
```

- `list` shows every log on PX4 by date, with its size and the matching file
  if it is already on this computer.
- `pull` copies every log that is not here yet into `px4-logs/` in the
  workspace (untracked). `--latest`, `--id N` (repeatable) and
  `--since YYYY-MM-DD` narrow the selection, `--repull` fetches a log again and
  `--dest DIR` writes elsewhere. Each log shows its progress from PX4 to the Pi
  and from the Pi to this computer, and is verified by size and SHA-256 before
  it is kept.
- A log counts as already pulled when a `.ulg` file in `px4-logs/` has exactly
  its size and a date within a day, so logs downloaded earlier with
  QGroundControl are recognised too.
- `pull` refuses unless the aircraft is disarmed and landed. It shares the
  Runtime API's MAVSDK connection, so the runtime keeps running.
- Log dates and names are PX4's clock, in UTC (PX4 has no time zone;
  `SDLOG_UTC_OFFSET` is 0), and `list` shows them in UTC. With a GPS fix PX4
  takes the time from GPS. Without one, PX4 restores the time saved at its last
  power-off, so its clock falls behind by every power-off; the Runtime API on
  the Pi therefore sets PX4's clock from the Pi (see below). `list` adds a note
  when PX4's clock is still off.

## Rosbags

The aircraft's recordings stay on the Pi under
`/home/iii/ws/runtime_logs/rosbags`, one directory per run, named after the
mission and its start time (for example `opti_track_hover_20261201_132302`).

```bash
iii --runtime-target opti_track --host iii.local rosbag list
```
```bash
iii --runtime-target opti_track --host iii.local rosbag pull --latest
```

- `list` shows every recording with its start (UTC), length, size, state
  (`finished`, `recording`, or `incomplete` when it was cut off), and whether
  it is already on this computer.
- `info <name>` shows one recording's length, size, and messages and rate per
  topic.
- `pull` copies every finished recording not on this computer yet into
  `rosbags/` in the workspace (untracked); `--latest`, `--name NAME`
  (repeatable) and `--since YYYY-MM-DD` narrow it, `--repull` and `--dest DIR`
  as for PX4 logs. It shows progress, keeps a copy only when every file matches
  the Pi's, and never deletes anything on the Pi. A recording still in
  progress is not pulled.
- `status`, `start`, `stop`, `delete` and `clear` act on the Pi's recorder.

The Pi's recorder deletes the oldest finished recordings once they exceed
10 GB (`/mission/rosbag_recorder/retention_max_bytes`), always keeping the
newest one, so pull after each session.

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
