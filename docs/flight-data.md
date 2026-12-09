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

III keeps running after a flight: a cut changes nothing in the running
system. PX4's SD card is the store for PX4 logs: at each cut the daemon only
lists them (no download) and the flight names its log(s) `on_px4`; `iii
flight-data pull` downloads them (see "PX4 logs on demand").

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
the step). PX4 logs are not listed or downloaded until the clock is trusted,
since they are matched to flights by time. Each such flight keeps its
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
flight-data/<profile>/px4-only/<UTC close>Z.ulg      PX4 logs of no flight, pulled by name
                                                     ('iii flight-data pull --px4-log'), named by
                                                     PX4's listed (last-written = disarm) time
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
px4_logs:                               # listed at each cut, pulled on 'iii flight-data pull'
  - {file: 2026-12-02_14-03-01Z.ulg, size: 16009415, state: pulled, listed: 2026-12-02T14:12:41Z}
  - {file: 2026-12-02_14-25-12Z.ulg, size: 9123300, state: on_px4, listed: 2026-12-02T14:25:12Z}
    # on_px4 | downloading | pulled | missing (older daemons: pending = on_px4, staged = pulled).
    # file: PX4's listed (last-written) time while on PX4, the creation time once pulled.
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
| `node_not_active`, `node_active` | `node`, `source` (`event`, `query`), (`state`); a node wanted active and not stopped by supervision that is not ACTIVE (a wrapper whose process died or stopped publishing deactivated itself), and its return |
| `recording_started`, `recording_stopped` | `bag`, (`error`) |
| `recording_dropped` | `bag`, `reason` |
| `px4_log_listed`, `px4_log_missing` | `file`, `size`, (`listed`) |
| `px4_log_listing` | `reason`, `result` (`listed`, `failed`), `tries`, (`logs`, `new`, `sd_card_error`, `error`) |
| `px4_sd_card` | `reason`, `result` (`read`, `failed`), `tries`, (`error`); only after a failed SD card read |
| `px4_log_download_started`, `px4_log_pulled`, `px4_log_download_failed` | `file`, `size`, (`downloaded_as`, `seconds`, `error`, `cancelled`) |
| `px4_log_torn` | `file`, `size`, `found_size`, `listed_as` |
| `px4_log_renamed` | `file`, `size`, `renamed_from` |
| `flight_closed` | `reason` |
| `clock_unsynchronized`, `clock_synchronized` | `detail`, (`corrected_seconds`) |
| `px4_clock_set` | `set_at`, `offset_seconds`, `detail` |
| `px4_reboot` | `forced`, (`overridden`) |
| `px4_reboot_completed`, `px4_reboot_failed` | `seconds`, (`heartbeat_after_seconds`, `error`) |
| `flight_renamed` | `previous_id` |
| `error` | `detail` |

The CLI and the GUI build the flight's segments from it: ground before the
first arm, each airborne stretch (takeoff to landing), each mission run, each
custom operation. `iii flight-data info` and the MCP `flight_data` timeline
show every other event as a one-line instant (the MCP segment carries its
`event` and `fields`), for example `PX4 rebooted (planned) in 41 s`, `PX4 logs
listed after 3 tries (link connected): 12 on PX4, 1 new`, `PX4 log listing
failed after 5 tries (cut): ...`, `PX4 SD card read after 2 tries`.
Consecutive node starts or stops for the same reason are one instant
(`4 nodes started (system start)`); `flight_opened` and `flight_closed` are
the record's start and end.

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
- **PX4 clock.** It keeps PX4's clock on UTC without GPS (`real`,
  `opti_track`): 5 s after the link connects, then every 30 s. A check that
  cannot read PX4's time (PX4's shell not answering yet after a reboot) is
  tried again after 2, 5 and 8 s while disarmed, then the 30 s rhythm
  resumes.
- **PX4 logs** ("PX4 logs on demand" below): listed at each cut, downloaded
  on request.
- **Refusals.** While a PX4 log downloads (or PX4 still sends a cancelled
  one), the daemon refuses `restart`, `shutdown`, `kill-session`, `service
  stop` and `service restart` with the file, progress and time left (they
  could stop III's arming authority or the DDS agent, which keep the
  aircraft on the ground meanwhile; `start` and `stop` touch neither);
  `iii deploy dev`, `iii deploy missions`, `iii host provision`, `iii px4
  param-baseline`, a flight controller reboot and a mission start read the
  same state (`px4_log.blocking`) and refuse too. While the flight controller
  reboots, `boot`, `start` and `restart` are refused (`PX4_REBOOT_IN_PROGRESS`).
- **Flight controller reboot** (`iii px4 reboot`, daemon command
  `px4_reboot`, see [PX4 parameter baselines](px4-parameter-baselines.md)):
  sent through the PX4 link, refused unless PX4 reports disarmed and landed,
  no mission or custom operation is active, no PX4 log downloads, no
  lifecycle command runs and III's flight stack is stopped. The open flight's
  timeline gets `px4_reboot` and `px4_reboot_completed` or
  `px4_reboot_failed`. The link loss does not cut the flight (a lost link
  makes armed and in-air unknown, which fires nothing), the PX4 logs are
  listed again when the link returns (tried again while PX4's logger comes
  up, below) and once more when PX4's parameters answer unless that listing
  succeeded, and the clock keeper checks PX4's clock at once; a setting from
  before the reboot does not hold back a new one.
- **Retention.** Whole flights, oldest first, beyond `III_FLIGHT_DATA_MAX_BYTES`
  (default 40 GB) or when free space drops below `III_FLIGHT_DATA_MIN_FREE_BYTES`
  (default 15 GB); never the open flight. The limits come from the environment
  (`/etc/iii/runtime.env` on the Pi, rendered by `iii host provision`;
  `setup/paths.bash` for the devcontainer).
  - **Only pulled flights go** on the aircraft profiles (`real`, `opti_track`,
    `hil`). After a pull, `iii flight-data pull` fingerprints each complete
    copy and the host writes `.pulled.json` (the flight's files and sizes)
    into every flight whose files still match; `unknown/.pulled.json` covers
    the unclaimed PX4 logs. A flight counts as pulled while its files match
    that list, so a PX4 log downloaded into it later makes it unpulled again
    until the next pull. The marker is neither copied nor listed.
  - **PX4 logs of no flight** (`px4-only/`) count one log at a time: a pull
    that has the log here at the host's size (copied now, or already here and
    the same SHA-256) adds it to `px4-only/.pulled.json`, keeping the notes of
    the other logs still there at their noted size. Each log counts as pulled
    while the note lists it at its present size; retention deletes it like a
    flight, oldest first by its name.
  - **Storage warning.** When the limits would delete flights that were not
    pulled, they are kept and the daemon raises a warning (`storage.warning`,
    kind `unpulled`; a `storage_warning` timeline event; a banner on every
    GUI page; a problem in `iii flight-data status`); retention then runs
    every minute, so a pull frees space soon. Recording continues.
  - **Hard floor.** Below `III_FLIGHT_DATA_HARD_FLOOR_BYTES` free (default
    2 GB) the bag stops and no new bag starts, with an `error` in the
    timeline, `recording.blocked` and `recording.error`, warning kind `floor`
    and a failed "Recording storage" preflight item; nothing unpulled is
    deleted. Above the floor plus 0.5 GB recording resumes in the open
    flight (`rosbag_2`, ...). Checked every 5 s.
  - **SIM** (a workstation; nothing to pull): only the size budget deletes
    flights, oldest first, pulled or not. Free space never deletes a flight
    (`min_free_bytes` is null); below 15 GB free the warning kind is
    `low_space`; the hard floor still stops recording.
  - Other processes filling the disk therefore never delete flight data
    that was not pulled.
- **Power loss.** The Pi is powered off at the battery, so everything is
  written as it happens and fsynced: the active bag every 5 s and a stopped
  bag (its `metadata.yaml` included) at once, and a downloaded PX4 log before
  it is renamed into place and noted as pulled. Without the fsync, ext4 keeps
  a rename across a power loss but not the file's data, which leaves an empty
  file. At the next start the daemon closes the previous open flight as cut
  off. It reindexes (`ros2 bag reindex`) any flight's bag that has recorded
  data but no `metadata.yaml`, or an empty one, and deletes stale `.part`
  downloads. A pulled PX4 log whose file differs from the size the ledger
  noted is deleted, the ledger notes the removal and the flight lists it as
  `on_px4` again (`px4_log_torn`); the next pull downloads it again.

The daemon's status (`flight_data` in its status reply) carries the open
flight, the last closed flight (`last_flight`), the recording, the PX4 link,
the PX4 logs (`px4_log`), the storage and the flight controller reboot
(`px4_reboot`); the Runtime API and the CLI read it from there. The Runtime
API reports a lost PX4 link as a warning, except while a planned reboot runs
within its timeout (180 s): then the loss and return are info, and the GUI
shows the reboot's stages instead of a vehicle fault (see
[PX4 parameter baselines](px4-parameter-baselines.md)).

## PX4 logs on demand

PX4's SD card holds every PX4 log until `iii flight-data pull` asks for it.

- **Listing.** At each cut (and at daemon start, and whenever the PX4 link
  comes back, e.g. after a PX4 reboot), while disarmed and once the onboard
  clock is trusted, the daemon lists PX4's logs (about a second of MAVLink
  traffic, no download) until the newest one holds still, and notes every log
  no flight knows yet in the flight in which it ended (`px4_log_listed`,
  state `on_px4`): by PX4's listed last-write time a few seconds back, since
  PX4 closes the log a moment after the cut. A log that ended outside every
  flight (a pilot-only flight while III was not booted, or before this tree
  existed) is only counted (`unattributed_count`, the ones not pulled yet)
  and downloaded only by name ("PX4 logs of no flight" below). A log a
  flight lists as `on_px4` that PX4 no longer lists is `missing`
  (`px4_log_missing`).
- **Failed listings.** A listing that fails (right after a reboot PX4's
  logger and SD card may not answer yet; a MAVLink timeout) is tried again
  after 2, 5, 8 and 15 s: five tries over about 30 s. The tries run on the
  downloader's own schedule, so nothing else waits for them and the PX4
  link's lock is free between them. No try runs while the aircraft is armed,
  the link is down or the clock is not trusted; the tries go on once it is
  disarmed again. A new listing (a cut, the link connecting again) starts
  afresh. The daemon's journal has one line per failed try and one for the
  listing; the open flight's timeline gets the outcome (`px4_log_listing`
  with `tries`). A listing whose tries all fail is one error
  (`px4_log.last_error`, `result: failed` on the timeline) and waits for
  the next cut, link connect or pull. A failed SD card read (`sd_card.error`)
  is tried again the same way without listing again (`px4_sd_card`).
- **PX4's log rotation.** Each listing also reads `SDLOG_DIRS_MAX` and the SD
  card's size and free space (`STORAGE_INFORMATION`). PX4's logger deletes its
  oldest log folders (one per UTC day) at boot while there are more than
  `SDLOG_DIRS_MAX` (0: no limit) or less than 300 MB (at most 10 % of the
  card) free. The logs still on PX4 that the next boots may delete (counting
  a new day's folder and one more flight like the largest log) are `at_risk`
  and `px4_log.warning` says so; `iii flight-data status` shows it as a
  problem.
- **Download.** `iii flight-data pull` asks the daemon (Runtime API `POST
  /cli/flight-data/px4-download`, daemon command `flight_data_px4_download`)
  to download the selected flights' `on_px4` logs into their `px4/` folders.
  It is refused unless the PX4 link is up, the aircraft is disarmed and
  landed and the onboard clock is trusted (`PX4_LOG_DOWNLOAD_REFUSED` with
  the reason), and unless III's arming authority reports and is registered
  with PX4 ("III not running" below). The request may also name PX4 logs (`px4_logs`, "PX4 logs
  of no flight" below) or only list PX4's logs (`list`). The daemon lists PX4's logs again, engages the arming lock
  (below) and downloads one log at a time to `.part` files renamed when
  complete and checked against PX4's size, named by creation (PX4's listed
  time minus the log's span). `px4_log.request` follows it (state,
  done/total, error); the CLI polls it.
- **Per flight or per request.** The daemon downloads only into its own
  profile's flights. A requested flight it cannot serve (a flight of another
  profile, no such flight, the open flight) is skipped with its reason (the
  reply's `skipped`: `flight_id`, `reason` `other_profile`, `unknown` or
  `open`, `detail`) and the rest is downloaded. Only request-level reasons
  refuse the whole request, each with its own text: the gate (link down,
  armed or not landed, clock not trusted), another download running, III's
  arming authority not running, not registered or not confirming the hold,
  and a `--px4-log`
  name that matches no log. A flight cut without a PX4 log noted yet is asked
  for (its log is listed first) only while the daemon has not listed PX4's
  logs since it ended (`px4_log.last_listed_at`); one that ended before that
  listing has none to wait for.
- **Arming lock.** MAVSDK cannot stop a log download: closing the stream only
  stops the progress reports, `mavsdk_server` keeps requesting the rest from
  PX4, and an orphaned transfer crosses the next one's retries. So a download
  must never overlap a flight: the daemon holds arming at III's arming
  authority (`system_daemon/px4_log_download`, "PX4 log download running";
  [Runtime launch and node graph](runtime-launch-and-node-graph.md), section
  7), which has PX4 deny arming in every mode, for RC and QGroundControl too.
  A download starts only once the authority's status shows the hold
  reported to PX4 (PX4 asked after the hold was placed) while registered,
  within 10 s; the daemon refreshes the hold every 3 s (ttl 10 s: a dead
  daemon's hold expires) and checks before each further log that the
  authority still confirms it. After the download the daemon releases the
  hold and waits (at most 5 s) until PX4 has asked the authority again, so
  arming is not denied for it afterwards. QGroundControl may show only a
  generic arming-check failure (PX4 has no text for III's event id); the GUI,
  `iii system status` and `iii flight-data status` say why.
- **III not running.** The system daemon runs whether III is booted or not
  (its profile comes from `/etc/iii/runtime.env`): it keeps the PX4 link,
  lists PX4's logs at its start and whenever the link connects, and answers
  `iii flight-data px4-logs`. No flight is open, so arming and disarming
  while III is down neither cut nor list. The arming authority is a
  boot-level entity: without a booted III it does not run, and no download
  may run without it (MAVSDK cannot stop one). The authority reports about
  once a second; when it has not reported for 5 s (or ever since the daemon
  started), or reports that it is not registered with PX4 (PX4 not on the
  DDS agent), the daemon refuses every download at once
  (`PX4_LOG_ARMING_CHECK_NOT_RUNNING`: "III's arming authority has not
  reported ...; boot III ('iii system boot') and pull again", or "... is not
  registered with PX4 ..."): it cannot hold, so the logs stay on PX4. A
  started stack is not needed. The hold is never skipped. An authority that
  runs but does not confirm the hold within 10 s refuses the same way once
  the request is accepted (`PX4_LOG_ARMING_CHECK_NOT_CONFIRMED`). `iii
  flight-data pull` then copies nothing and names `iii system boot` and `iii
  system status`. If the aircraft
  arms during a download anyway (the authority stopped mid-download),
  the daemon stops following the download, moves its `.part` aside and
  watches it until PX4 has finished sending it (`draining`; lifecycle
  commands stay refused), and the log stays `on_px4` for the next pull. The
  PX4 link is never restarted, armed or not.

## PX4 logs of no flight

A pilot-only flight (flown while III was not booted) leaves a PX4 log that
ends outside every flight. `iii flight-data pull --px4-log <which>`
(repeatable) has the daemon download it by name, in the same download
request, under the same gate (link up, disarmed and landed, clock trusted)
and arming hold; with III not booted it is refused (above).

- **Which.** Each `--px4-log` names one of PX4's closed logs in the
  request's own fresh listing:
  - `latest`: the newest log PX4 lists;
  - `latest-flown`: the newest log that holds a flight. Walking back from the
    newest log, the daemon downloads one candidate at a time (or reads it
    where the host has it already) and stops at the first with a flight: a
    `vehicle_land_detected` sample with `landed` 0, or a `vehicle_status`
    `takeoff_time` other than 0 (PX4's commander sets it at the takeoff and
    resets it at the disarm). At most 5 candidates; the ones without a flight
    stay downloaded (marked "no flight in it"). The log's size is no test:
    a log PX4 kept from boot while the aircraft sat on the bench is as large
    as a flight (a 97 MB log of the OptiTrack lab holds none);
  - `<id>`: PX4's log id (`iii flight-data px4-logs`);
  - `<UTC time>` (`2026-12-04T14:06:04Z`, `2026-12-04 14:06:04` or a log
    name `2026-12-04_14-06-04Z[.ulg]`): the log whose listed time (PX4's last
    write, the disarm) is closest, within `--px4-log-tolerance` (default
    60 s). A match within 2 s wins; otherwise more than one log within the
    tolerance is ambiguous and refused, naming the candidates.

  A name that matches no closed log, or is ambiguous, refuses the whole
  request before anything downloads (`PX4_LOG_SELECTION_FAILED`).
- **Where.** A named log that ends in a closed flight goes into that flight
  like any other (and the pull copies that flight); one that ends in the open
  flight waits until it closes; one that ends in no flight goes into
  `<flight-data root>/<profile>/px4-only/<UTC close time>Z.ulg` on the host,
  named by PX4's listed time and not renamed to its creation, with the same
  `.part`, fsync, ledger (`px4_only: true`) and rename rules, and the same
  torn-file check at start. A log on the host already at PX4's size is not
  downloaded again.
- **The copy.** The pull then copies the host's `px4-only/` to
  `flight-data/<profile>/px4-only/` here. It never overwrites a file here: a
  log here under the same name is compared by size and SHA-256 (a log
  fetched by hand earlier counts as pulled when identical); one that differs
  is kept, reported as WARN and not noted as pulled. Logs here that the host
  no longer has do not matter. Each log here at the host's size is noted in
  the host's `px4-only/.pulled.json` (Retention above).
- **Alone or with flights.** `--px4-log` alone pulls only the logs named
  (and the flights they end in); with `--latest`, `--name`, `--all` or
  `--since` it pulls those flights too. A plain `iii flight-data pull` also
  copies any `px4-only/` log not here yet.

`iii flight-data px4-logs` lists PX4's logs (newest first, `--limit`, 0 for
all) without downloading anything: id, listed (close) time, size, the flight
each ends in or "no flight", whether the host has it (`px4-only`, `yes`,
`no`, `missing`, `being written`) and whether this computer has it. It needs
the gate (link up, disarmed, clock trusted) but not III, and does not block
lifecycle commands.

```bash
iii --runtime-target real --host iii.local flight-data px4-logs
iii --runtime-target real --host iii.local flight-data pull --px4-log latest-flown
iii --runtime-target real --host iii.local flight-data pull --px4-log 12 --px4-log 2026-12-04T14:06:04Z
```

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
  open flight is the new, empty one), recording, PX4 link, PX4 logs (how many
  are still on PX4 or missing, the download in progress with file, progress
  and time left, whether arming is refused, PX4's SD card and the rotation
  warning), storage.
- `list`: one line per flight: start, length, flown or not, airborne time,
  missions, PX4 logs (pulled, on PX4, missing), size, here or not.
- `info <flight>`: the record (each PX4 log's state) and its timeline as
  segments.
- `px4-logs`: PX4's logs with id, close time, size, their flight or "no
  flight", on the host, here ("PX4 logs of no flight").
- `pull`: first has the daemon download the selected flights' PX4 logs still
  on PX4 (and the logs `--px4-log` names) onto the runtime host (refused unless the aircraft is disarmed and
  landed: the pull then copies nothing and says why; `--skip-px4-download`
  copies without them), then copies the flights to the same path under
  `flight-data/` here (`--latest`: the newest flown flight; `--since`;
  `--all`: every closed flight, flown or not, for the end of the day). The
  selection spans every profile on the host, but the download asks only for
  the flights of the daemon's profile (its `profile` in the status): the
  flights of another profile (an OptiTrack lab session on a Pi now
  provisioned for `real`) are copied all the same, and each of their PX4 logs
  still on PX4 is a WARN "not downloaded" with the reason; a pull while the
  host runs that profile (`iii host provision --profile <profile>`)
  downloads them into their flights. It
  ends with a report, one line per part of each flight: the rosbag
  (readable, duration, topics against the profile's topic list, gaps between
  bags, cut off), the III logs (node logs, journal) and each PX4 log
  (pulled, still on PX4, missing), each OK or WARN; the closing `Result:` is
  a warning when anything is missing or cut off. Ctrl-C leaves a running PX4
  log download to finish on the runtime host.
- `clear`: deletes flights on the host after one confirmation that names
  every flight not here yet; never the open flight.

In SIM the devcontainer's `/home/iii/ws` is the checkout, so SIM flights land
directly in `flight-data/sim/`; `pull` there downloads the PX4 logs and
reports without copying.

The runtime host is reached by its name (`--host`, default `iii.local`). When
a `.local` name does not resolve, `iii flight-data` uses its last known
address like every other host command (`iii.host_resolution`: one note line,
SSH host-key checking kept strict through `HostKeyAlias`).
