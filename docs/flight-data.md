# Flight data

Everything a flight leaves behind (rosbag, III logs, PX4 logs) is kept
together in one record per flight, written on the runtime host as it happens
and mirrored to the ground computer. This page is the design and the
reference for the system daemon's flight data module, the Runtime API, the
GUI and `iii flight-data`.

## Flights

A **flight** runs from III boot, or from the previous cut, to the next cut.
The next flight starts at the cut, so flights cover all time from III boot to
shutdown with no gaps: ground preparation belongs to the flight it prepares.

A **cut** happens when the aircraft is disarmed and nothing holds the flight
open:

- a mission is active (the mission executor's `/mission/status`
  `mission_active`): disarming during a mission (for example to charge on the
  line) never cuts;
- a custom operation is active and the gripper reports `CLOSED`
  (`GripperStatus`; the gripper is magnetic and only reports closed on a
  conducting cable): the aircraft is perched on the line. In every other case
  a disarm during a custom operation cuts.

When the hold ends while disarmed (the mission ends, the gripper opens), the
cut happens then. Boot while armed: the first flight is open and the first
disarm without a hold cuts it.

A flight without a takeoff is **not flown**: its data is kept, but listings
mark it, flight counts skip it and `--latest` ignores it. Flights are decided
from PX4's telemetry (armed, landed/in air) read by the system daemon.

PX4 logs from boot until the first disarm, then from each arm until disarm
(`SDLOG_MODE` 1). A PX4 log belongs to the flight in which it ends (its
disarm). If PX4 booted before III, the first flight's PX4 log starts before
the flight; the timeline says so.

A daemon restart (deploy) or a power loss ends the open flight as cut off;
the next daemon start opens a new flight.

The Pi has no real-time clock: after a power cycle its clock is stale (days
or months behind) until chrony synchronizes it. A flight opened before that
is still recorded from the start, marked `clock_synchronized: false`. When
the clock steps, its times (`started_at`, `ended_at`, every timeline time
written before the step) move by the step and its folder is renamed to its
true start (`flight_renamed`); the recording restarts into the renamed
folder. If nothing ran in the flight before the step (no node started, no
arm), the bag recorded before the step holds only a few seconds of stale-stamped
daemon messages. It is dropped (`recording_dropped`) and the restarted
recording takes `rosbag/`. Otherwise it is kept and the recording continues in
`rosbag_2/`. Once chrony reports the clock synchronized the flight
gets `clock_synchronized: true`. Bag message stamps and node log lines
written before the step keep the stale clock (`clock_corrected_seconds` is
the step). PX4 logs are not downloaded until the clock is trusted, since
they are matched to flights by time. Each such flight keeps its
`clock_reference` (the boot id, wall minus monotonic time), so a daemon
restarted before the clock synchronizes re-dates the flights the previous
one left, the cut-off one included. A flight of an earlier boot (power lost
before synchronization) keeps `clock_synchronized: false` and its stale
name: its monotonic reference is gone.

## Storage

The tree is the same on the runtime host (`/home/iii/ws/flight-data`) and on
the ground computer (`flight-data/` in the checkout). Git ignores it apart
from its `.gitignore`; `iii deploy dev` never touches it.

```
flight-data/<profile>/<UTC date>/<UTC start>Z/       one flight
  flight.yaml       the record (below), rewritten atomically as things happen
  timeline.jsonl    append-only events, one JSON object per line, fsynced
  rosbag/           the flight's bag: metadata.yaml, *.mcap (split hourly)
  px4/<UTC start>Z.ulg       the PX4 log(s) that end in this flight, named by
                             creation (PX4's listed last-write time minus the log's span)
  logs/<node>/output.log     each III node's output during the flight
  logs/journal/runtime_api.log, logs/journal/system_daemon.log
flight-data/<profile>/unknown/px4/<UTC start>Z.ulg   PX4 logs no flight claims
flight-data/<profile>/current -> <UTC date>/<UTC start>Z   the open flight (runtime host)
```

Live log followers (`iii system logs --follow`, the tmux panes) read through
`current`, so they move to the next flight at each cut.

`<profile>` is the runtime profile (`sim`, `hil`, `opti_track`, `real`),
never configured by hand. The flight id is its folder name, the UTC start
`YYYY-MM-DD_HH-MM-SSZ` (`_2`, `_3` on a clash).

### flight.yaml

```yaml
id: 2026-12-02_14-02-10Z
profile: opti_track
host: iii
source: <git describe of the runtime host's workspace>
started_at: 2026-12-02T14:02:10Z        # ISO 8601 UTC
start_reason: iii_boot | cut | daemon_start
ended_at: 2026-12-02T14:12:40Z          # absent while open or if cut off
end_reason: cut | shutdown | daemon_stop # absent while open; cut off = absent after the next start
previous: 2026-12-02_13-40-02Z          # or null
next: 2026-12-02_14-12-40Z              # set when the next flight opens
flown: true                             # a takeoff happened; false once closed without one
takeoffs: 1
airborne_seconds: 412.0
missions: [opti-track-hover]            # catalog ids run in the flight, in order
custom_operations: 0
px4_logs:                               # filled as PX4 logs are staged into px4/
  - {file: 2026-12-02_14-03-01Z.ulg, size: 16009415, state: staged}   # pending | downloading | staged
rosbag: {directories: [rosbag], size_bytes: 0, topic_count: 31, manifest: opti_track}   # every bag folder (rosbag_2, ... after a recorder restart)
clock_synchronized: true                # only on flights opened before the clock was synchronized
clock_corrected_seconds: 4419332.2      # the clock step their times were corrected by
clock_reference: {boot_id: 3f1c..., offset: 1796220000.123}   # to re-date them, also after a daemon restart
```

### timeline.jsonl

One JSON object per line, `{"t": "<ISO UTC>", "event": "<name>", ...}`:

| event | fields |
| --- | --- |
| `flight_opened` | `reason` (`iii_boot`, `cut`, `daemon_start`), `previous` |
| `px4_log_started_before_flight` | `px4_boot` or `log_start` |
| `armed`, `disarmed` | |
| `takeoff`, `landed` | |
| `mission_started`, `mission_ended` | `mission_id`, (`result`) |
| `custom_operation_started`, `custom_operation_ended` | `operation_id` |
| `gripper_closed`, `gripper_opened` | |
| `cut_held` | `reason` (`mission`, `gripper_on_cable`) |
| `node_started`, `node_stopped` | `node`, (`reason`) |
| `auto_stop` | `stopped` [nodes], `kept` [nodes] |
| `recording_started`, `recording_stopped` | `bag`, (`error`) |
| `px4_log_download_started`, `px4_log_staged`, `px4_log_download_failed` | `file`, `size`, (`error`) |
| `flight_closed` | `reason` |
| `clock_unsynchronized`, `clock_synchronized` | `detail`, (`corrected_seconds`) |
| `flight_renamed` | `previous_id` |
| `error` | `detail` |

The CLI and the GUI build the flight's segments from it: ground before the
first arm, each airborne stretch (takeoff to landing), each mission run, each
custom operation.

## The system daemon's flight data module

The system daemon (`iii-system-daemon`, Supervision) owns flight data:

- **PX4 telemetry.** It connects to the PX4 link (below) as a MAVSDK client
  and follows armed, landed/in air and the connection.
- **ROS inputs.** `/mission/status` (`MissionModeStatus`), the custom
  operation status (`CustomOperationModeStatus`) and the gripper status
  (`/payload/charger_gripper/gripper_status`).
- **Cuts.** It decides cuts (above), closes the flight and opens the next.
- **Recording.** One `ros2 bag record` per flight with the profile's topic
  list (`config/recording/<profile>.yaml` in Supervision; one list per
  profile, no mission overlays). At a cut the new bag starts before the old
  one stops. `ros2 bag record` keeps discovering topics, so publishers that
  appear later (PX4 topics once the agent connects, nodes started later) are
  recorded. Its own output goes to `logs/ros2_bag/output.log`.
- **III logs.** Each managed node's captured output goes to the open flight's
  `logs/<node>/output.log`, switching at each cut. ROS's own log files are
  disabled (`--disable-external-lib-logs`); the captured output holds the
  same lines. The Runtime API's and the daemon's journals are copied into
  `logs/journal/` about every 30 s and at each cut.
- **Auto stop.** At a cut, on `real` and `opti_track`, it stops every III node
  and service except the profile's keep-running list (`keep_running_on_auto_stop`
  in the system spec), default: `configuration_server`, `tf`, `charger_gripper`,
  `hough_transformer`, `pl_dir_computer`, `pl_mapper`,
  `powerline_overview_provider`, `pylon_overview_provider`, `cable_camera`,
  `mmwave`. `iii system start` brings the rest back.
- **PX4 clock.** It keeps PX4's clock on UTC without GPS (`real`,
  `opti_track`).
- **PX4 logs.** It downloads PX4's logs into the flights' `px4/` folders:
  first the log PX4 closed at the cut (always first), then the back-fill of
  older closed logs not staged anywhere (newest first; a log goes into the
  flight in which it ended, by PX4's listed last-write time a few seconds
  back, since PX4 closes the log a moment after the cut; else
  `unknown/px4/`). If the newest log cannot be listed or downloaded after
  three attempts, the flight's timeline gets an `error` and the back-fill
  takes it. On `real` and
  `opti_track` it downloads only while disarmed and with the link nodes
  stopped; on `sim` and `hil` whenever disarmed; on every profile only once
  the onboard clock is trusted (`waiting_for_clock`). Downloads go to `.part`
  files renamed when complete and checked against PX4's size; arming
  cancels a download (it resumes after the next cut).
- **Refusals.** While the newest log downloads, the daemon refuses `boot`,
  `start`, `restart`, `shutdown` and `kill-session` with the file, progress
  and time left; `iii deploy dev`, `iii deploy missions`, `iii host
  provision`, `iii px4 param-baseline`, a flight controller reboot and a
  mission start read the same state and refuse too. The newest log also
  waits (and commands stay refused) while PX4 finishes sending a cancelled
  download, which MAVSDK cannot stop; the refusal says so. The back-fill
  never blocks: a refused command pauses it and is then allowed.
- **Retention.** Whole flights, oldest first, beyond `III_FLIGHT_DATA_MAX_BYTES`
  (default 40 GB) or when free space drops below `III_FLIGHT_DATA_MIN_FREE_BYTES`
  (default 15 GB); never the open flight. Both come from the environment
  (`/etc/iii/runtime.env` on the Pi, rendered by `iii host provision`;
  `setup/paths.bash` for the devcontainer).
- **Power loss.** The Pi is powered off at the battery, so everything is
  written as it happens and fsynced: the active bag every 5 s and a stopped
  bag (its `metadata.yaml` included) at once, and a downloaded PX4 log before
  it is renamed into place and noted as staged. Without the fsync, ext4 keeps
  a rename across a power loss but not the file's data, which leaves an empty
  file. At the next start the daemon closes the previous open flight as cut
  off. It reindexes (`ros2 bag reindex`) any flight's bag that has recorded
  data but no `metadata.yaml`, or an empty one, and deletes stale `.part`
  downloads. A staged PX4 log whose file differs from the size the ledger
  noted is deleted and downloaded again from PX4 (`px4_log_torn` in the
  flight's timeline).

The daemon's status (`flight_data` in its status reply) carries the open
flight, the last closed flight (`last_flight`), the recording, the PX4 link, the PX4 log download, the auto stop and
the storage; the Runtime API and the CLI read it from there.

## The PX4 link

`mavsdk_server` runs as its own unit, `iii-px4-link.service`, on the MAVLink
endpoint of the profile, serving gRPC on `127.0.0.1:50051`. It keeps running
through daemon and Runtime API restarts. The system daemon (flight data,
clock, PX4 logs) and the Runtime API (flight commands, GUI telemetry,
parameters) are both clients of it.

## Getting the data

```bash
iii --runtime-target opti_track --host iii.local flight-data list
iii --runtime-target opti_track --host iii.local flight-data pull --latest
```

`iii flight-data`:

- `status`: the open flight, the last closed flight (right after a cut the
  open flight is the new, empty one), recording, PX4 link, PX4 log download
  (file, progress, time left, back-fill left), auto stop, storage.
- `list`: one line per flight: start, length, flown or not, airborne time,
  missions, PX4 logs (staged or still downloading), size, here or not.
- `info <flight>`: the record and its timeline as segments.
- `pull`: copies flights to the same path under `flight-data/` here
  (`--latest`: the newest flown flight; `--since`; `--all` includes not-flown
  flights). A flight whose PX4 log is still downloading is pulled and says
  so; a later pull completes it.
- `clear`: deletes flights on the host after one confirmation that names
  every flight not here yet; never the open flight.

In SIM the devcontainer's `/home/iii/ws` is the checkout, so SIM flights land
directly in `flight-data/sim/`.
