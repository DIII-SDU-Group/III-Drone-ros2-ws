# Flight data

Everything a flight leaves behind (rosbag, III logs, PX4 logs, the
parameters and software that ran, the missions as executed, the runtime
host's resources and the operator's commands) is kept together in one record
per flight, self-describing for analysis without outside knowledge, written on the runtime host as it happens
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

A daemon restart closes the open flight (`daemon_stop`) and the next start
opens a new one (`daemon_start`). A power loss or a crash ends the open
flight as cut off: the next daemon start closes it (`power_loss_or_crash`)
at its last recorded event (the previous boot's time, never the new boot's
stale clock; `last_event_at`), moves the recording's last files into it,
repairs a bag file left without its footer (`cut off (repaired)`),
reindexes its bag and writes its message definitions. A cut-off flight that
never took off and was disarmed when it ended (the aircraft switched off on
the ground) is `ended by power-off` (`cut_off_kind: ended_by_power_off`, an
INFO `flight_ended_by_power_off` event; `pull` and `verify` report it OK);
any other cut-off (flown, or armed at its end) stays an error.

**Operator cut.** `iii flight-data cut [--note TEXT]` (the GUI's "Cut
flight" on the Flight Data page, the Runtime API's `flight_data.cut`
command and `POST /cli/flight-data/cut`) closes the open flight cleanly and
opens the next (`operator_cut` as end and start reason; the note and the
requester in `flight_closed`): the bag split and its metadata written, PX4's
logs listed, the journal and the operator's commands copied, before the
answer. Use it before a battery swap or switching the aircraft off: the
record is then complete instead of cut off. Refused while PX4 reports the
aircraft armed or in the air, or a mission or custom operation is active.

**Idle split.** A flight open for 30 min (`III_FLIGHT_DATA_IDLE_SPLIT_S`, 0:
never) is cut once the aircraft has been idle for 2 min: disarmed, not in the
air, no mission or custom operation (end and start reason `idle_split`). III
left booted for days thus never grows one record without bound (a SIM left
booted from 12-04 to 12-09 recorded one 86 GB idle flight). The recording is
split there as at every cut; a flight is never split while armed or held. On a
devcontainer, set the variable (or any `III_FLIGHT_DATA_*` override) in the
git-ignored `.config/iii-dev.env`, which `setup/setup_dev.bash` reads, then
restart the system daemon; on the Pi it belongs in `/etc/iii/runtime.env`.

The Pi has no real-time clock: after a power cycle its clock is stale (days
or months behind) until chrony synchronizes it. A flight opened before that
is still recorded from the start, marked `clock_synchronized: false`. When
the clock steps, its times (`started_at`, `ended_at`, every timeline time
written before the step) move by the step and its folder is renamed to its
true start (`flight_renamed`); the recording, which records into its
live folder, follows the renamed folder and is split at the step, so the bag
recorded before it is a folder of its own. If nothing ran in the flight before the step (no node started, no
arm), that bag holds only a few seconds of stale-stamped
daemon messages. It is dropped (`recording_dropped`) and the recording
continues in `rosbag/`. Otherwise it is kept and the recording continues in
`rosbag_2/`; `rosbag.clock_offsets` names the kept bag and the seconds to
add to its message stamps (every bag of a closed flight re-dated this way
gets the same), which `pull` and `verify` honour when they place the bags
on the flight's time line. `resources.jsonl` lines written before the step
are re-dated with the timeline. Once chrony reports the clock synchronized the flight
gets `clock_synchronized: true`. Node log lines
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
  rosbag_definitions.json    every recorded type's ros2msg definition (the MCAP
                             carries them too; older bags and `ros2 bag record` lack the action types)
  px4/<UTC start>Z.ulg       the PX4 log(s) that end in this flight, named by
                             creation (PX4's listed last-write time minus the log's span)
  parameters/active.yaml     the active III parameter set (every managed value in force)
  parameters/updates.jsonl   every parameter update during the flight
  missions/<catalog id>/     each mission run: mission.yaml, its specification and trees
  resources.jsonl            the runtime host's resources at 1 Hz
  processes.jsonl            every process's command line and environment ("Runtime" below)
  logs/<process>/output.log  every III process's output during the flight
  logs/runtime_api/events.jsonl   the Runtime API's events (operator commands, results)
  logs/journal/runtime_api.log, system_daemon.log, px4_link.log, kernel.log
flight-data/<profile>/unknown/px4/<UTC start>Z.ulg   PX4 logs no flight claims
flight-data/<profile>/px4-only/<UTC close>Z.ulg      PX4 logs of no flight, pulled by name
                                                     ('iii flight-data pull --px4-log'), named by
                                                     PX4's listed (last-written = disarm) time
flight-data/<profile>/current -> <UTC date>/<UTC start>Z   the open flight (runtime host)
flight-data/<profile>/.recording/<recording>/   the boot's recorder's live folder (runtime host):
                                                the file being written, its output and owner.json
flight-data/.runtime_events.cursor   the Runtime API events' read position (runtime host)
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
source: <software.summary>             # e.g. III-v2.2-577-gb2198f8-dirty (3 dirty paths, diff 7fabcc79) on main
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
rosbag: {directories: [rosbag], size_bytes: 0, topic_count: 31, manifest: opti_track,   # every bag folder (rosbag_2, ... after a recorder restart or a clock step)
         segments: [{bag: rosbag, recording: 2026-12-02_14-00-01Z, files: [2026-12-02_14-00-01Z_3.mcap], split: true}],
         clock_offsets: {rosbag: 4419332.2}}   # seconds to add to a bag's stamps (recorded before a clock step)
cut_off: true                           # only on a flight a power loss or crash ended
cut_off_kind: ended_by_power_off        # or cut_off (flown, or armed at its end: an error)
last_event_at: 2026-12-02T14:12:38Z     # its last recorded event (its true end)
cut_off_repaired: true                  # its last bag file was closed at the next daemon start
clock_synchronized: true                # only on flights opened before the clock was synchronized
clock_corrected_seconds: 4419332.2      # the clock step their times were corrected by
clock_reference: {boot_id: 3f1c..., offset: 1796220000.123}   # to re-date them, also after a daemon restart
software:                               # "Software" below
  source: deploy_stamp                  # deploy_stamp | git | none
  summary: III-v2.2-577-gb2198f8-dirty (3 dirty paths, diff 7fabcc7998a2aabf) on main
  deployed_at: 2026-12-09T15:00:00Z
  deployed_from: {host: field-laptop, user: ffn}
  deployment: {version: {commit, describe, branch, dirty, dirty_paths, diff_sha256, submodules, lock_sha256,
               lock_deviations}, synced_paths, excluded_dirty_components, built}
  components: {src/III-Drone-Core: {commit, dirty, dirty_paths, deployed_at}, ...}
  build: {summary, built_at, built_on, version}   # the cross-built install's stamp
  packages: {iii_drone_core: 1.1.0, ...}          # every installed package's version
parameters: {parameter_set: tracked/default.yaml, source_file: ..., source_file_sha256: ..., revision: 12,
             count: 393, pending_boot: []}
boot_id: 3f1c...                        # the host's boot (its journal; "Power loss" below)
runtime:                                # how the processes ran ("Runtime" below)
  daemon: {pid: 1234, started_at: 2026-12-09T15:00:04Z}
  setup_drift: {state: current, detail: ...}     # changed: names the env/setup/code files that changed
  environment: {III_SYSTEM_PROFILE: real, ROS_DOMAIN_ID: "0", RMW_IMPLEMENTATION: rmw_fastrtps_cpp, ...}
  log_levels: {}                        # <NODE>_LOG_LEVEL set in the environment, e.g. {maneuver_controller: debug}
  log_level_default: info
  debug_ports: [...]                    # only when *_DEBUG_PORT variables are set
```

### timeline.jsonl

One JSON object per line, `{"t": "<ISO UTC>", "event": "<name>", ...}`:

| event | fields |
| --- | --- |
| `flight_opened` | `reason` (`iii_boot`, `cut`, `daemon_start`), `previous` |
| `px4_log_started_before_flight` | `px4_boot` or `log_start` |
| `armed`, `disarmed` | |
| `takeoff`, `landed` | |
| `mission_started`, `mission_ended` | `mission_id`, (`entry_hash`, `catalog_hash`: the catalog's content address of what ran), (`result`); a mission a Mission Exit ended also `exit_reason` (`operator mode change`, `operator stick override`, `PX4 failsafe`, `cable latch lost during the landing on the cable`), `px4_nav_state` and `px4_mode` (PX4's mode it handed over to) |
| `mission_start_cancelled` | `mission_id`, `elapsed_s`, `px4_nav_state`, `px4_mode`: PX4 left III Mission (the RC switch's Mission position) during its 1 s hold, so no mission started (`/mission/status` `start_cancelled_*`) |
| `px4_mode` | `nav_state`, `mode` (PX4's name, an external mode by the mission registry's name: `Hold`, `Inspection Demo`, `External 2`), `failsafe`, (`previous`, `failsafe_changed`; `initial` at the flight's open): PX4's mode or failsafe flag changed (`/fmu/out/vehicle_status_v1`) |
| `mission_content_recorded` | `mission_id`, `entry_hash`, `folder`, `files` |
| `processes_running` | `reason`, `processes` (`name`, `pid`): every process III runs as the flight opens |
| `process_started` | `node`, `pid`: an entity's process started (its first start; a respawn is `node_started`) |
| `parameters_recorded` | `parameter_set`, `revision`, `values`, `pending_boot` |
| `parameters_pending_at_boot` | `names`, `detail`: the server started in this flight with boot-only values pending a restart (a restart of the server within a boot, or a running node that holds another value; a new boot puts the pending values in force, [Configuration system](configuration-system.md) section 5.1) |
| `parameter_updated` | `source` (`gui`, `cli`, `mcp`, `sync`, `calibration`, `snapshot_load`, `ros_service`, `system`), `kind`, `revision`, `wal_sequence`, `changes` (`name`, `old`, `new`, `result`), (`more_changes`, `reason`) |
| `parameter_set_changed` | `parameter_set`, `previous`, `revision` |
| `operator_command`, `operator_command_result` | `command`, `request_id`, `source`, `client`, `accepted`, (`reason`, `requester`); `status`, (`message`) |
| `system_request` | `command`, `operation_id`, `outcome` (`started`, `accepted`, `refused`), `by`, `requester`, (`arguments`, `error`): a request to the system daemon, or an action an MCP tool or the CLI took past it, and who asked ("Requests" below) |
| `system_request_result` | `command`, `operation_id`, `outcome` (`succeeded`, `failed`), (`seconds`, `error`, `by`): how a `started` request ended |
| `recording_unhealthy`, `recording_healthy` | `reasons`, `arming_held` |
| `custom_operation_started`, `custom_operation_ended` | `operation_id` |
| `gripper_closed`, `gripper_opened` | |
| `cut_held` | `reason` (`mission`, `gripper_on_cable`) |
| `node_started`, `node_stopped` | `node`, (`reason`; a daemon service's automatic restart also `pid`, `attempt`, `max_attempts`; its exit `restart_in_s`) |
| `node_not_active`, `node_active` | `node`, `source` (`event`, `query`), (`state`); a node wanted active and not stopped by supervision that is not ACTIVE (a wrapper whose process died or stopped publishing deactivated itself), and its return (an entity in automatic recovery returns with `node_recovered`) |
| `recovery_scheduled` | `node`, `reason`, `attempt`, `max_attempts`, `delay_s`, (`previous_error`): an entity wanted active went down on its own (its wrapper's reason, its process's exit, or its lifecycle state) and the daemon's next recovery attempt is scheduled ([Supervision](supervision-and-process-management.md) section 10) |
| `recovery_attempt` | `node`, `reason`, `attempt`, `max_attempts`: an automatic recovery attempt starts (a `recover` lifecycle operation) |
| `node_recovered` | `node`, `reason`, `attempt`, (`down_s`): it is ACTIVE again (an entity), or ready again after an automatic restart (a daemon service) |
| `recovery_failed` | `node`, `reason`, `attempts`, `max_attempts`, (`last_result`, `gave_up`, `detail`): its attempts are used up; an entity stays down until the operator restarts it, a stack service until `iii system service start`, a boot-level entity keeps restarting (`gave_up: false`) |
| `recording_started`, `recording_stopped` | `bag`, `recording`, (`split`: the boot's recording continues; `files`: the files the flight got; `repaired`; `nice`; `error`) |
| `recording_recovered`, `rosbag_repaired` | `bag`, (`recording`, `files`; `file`, `kept_bytes`, `dropped_bytes`): a daemon start moved the live recording into its cut-off flight and closed a footerless file |
| `daemon_stopping` | `signal`, (`operation`, `operation_id`, `requested_by`): SIGTERM; the daemon stops (exits are its stop) |
| `flight_ended_by_power_off` | `detail`: a not flown, disarmed flight ended by switching off (INFO) |
| `recording_dropped` | `bag`, `reason` |
| `px4_log_listed`, `px4_log_missing` | `file`, `size`, (`listed`) |
| `px4_log_listing` | `reason`, `result` (`listed`, `failed`), `tries`, (`logs`, `new`, `sd_card_error`, `error`) |
| `px4_sd_card` | `reason`, `result` (`read`, `failed`), `tries`, (`error`); only after a failed SD card read |
| `px4_log_download_started`, `px4_log_pulled`, `px4_log_download_failed` | `file`, `size`, (`downloaded_as`, `seconds`, `error`, `cancelled`) |
| `px4_log_torn` | `file`, `size`, `found_size`, `listed_as` |
| `px4_log_renamed` | `file`, `size`, `renamed_from` |
| `flight_closed` | `reason`, (`operation_id`, `requested_by`: the request that closed it, a shutdown or an announced daemon stop or restart) |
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
  (`/payload/charger_gripper/gripper_status`); for the timeline only, PX4's
  vehicle status (`/fmu/out/vehicle_status_v1`, 2 Hz: the `px4_mode` events)
  and the mission status's last Mission Exit and mode registry.
- **Cuts.** It decides cuts (above), closes the flight and opens the next.
- **Recording.** One recorder per III boot, split at each cut, with the profile's topic
  list (`config/recording/<profile>.yaml` in Supervision; one list per
  profile, no mission overlays; `required_topics` for the recording health).
  The recorder is iii_drone_core's `flight_recorder`: rosbag2's own recorder
  on rclcpp's events executor ("Recorder cost" below), configured by
  `logs/ros2_bag/recorder_parameters.yaml`; where it is not installed, or
  with `III_FLIGHT_RECORDER=ros2`, `ros2 bag record` records with the same
  settings. The daemon's status names the one running (`recording.recorder`).
  The recorder records into a live folder outside every flight,
  `<profile>/.recording/<recording>/`, at niceness 10 (the manifest's `nice`;
  `III_FLIGHT_RECORDER_NICE` overrides). At a cut the daemon calls the
  recorder's own split service (`/rosbag2_recorder/split_bagfile`): the
  current MCAP file is closed and the next one opened in the same process, so
  there is neither a gap nor a second recorder subscribing every topic again
  (starting and stopping a recorder at every cut led the Pi's all-core bursts
  on 2026-12-14). The closed file moves into the closing flight's `rosbag/`
  and that folder is reindexed for its own `metadata.yaml`; the file being
  written moves into the flight open when the recording stops. Each flight
  names its files in `rosbag.segments` (bag folder, recording, files). When
  the split service fails the recorder is restarted instead (its bag
  finalized first; the error in the closing flight's `recording_stopped`).
  `<recording>/owner.json` names the flight the live files belong to, for
  the next daemon start after a power loss. The recorder keeps discovering topics (every 100 ms), so publishers that
  appear later (PX4 topics once the agent connects, nodes started later) are
  recorded. Its own output goes to the live folder's `output.log`; each
  flight's `logs/ros2_bag/output.log` gets the part of its own time (copied
  at each split and at the stop), the last flight's ending with the topics
  that lost samples in the middleware ("Transport loss" below).
- **III logs.** Every process III runs (each managed entity, each boot-level
  and stack service, the live visualization) has its captured output in the
  open flight's `logs/<process>/output.log`, switching at each cut. A log was
  created only by output, so a process quiet during a flight (mmwave, the
  configuration server, the DDS agent after its start) had none in a flight
  that a cut opened: at every flight open the daemon now writes a header line
  into each running process's log (pid, the flight its earlier output is in)
  and names them in `processes_running`. Output reaches the log at once:
  every supervised process runs line buffered (`stdbuf -oL -eL`, inherited
  by a wrapper's children; `PYTHONUNBUFFERED=1`; the DDS agent at `-v 4`, its
  session creation and loss). ROS's own log files are disabled
  (`--disable-external-lib-logs`). The journals of the Runtime API, the
  daemon, the PX4 link and the kernel (`journalctl -k`: USB disconnects,
  under-voltage, the OOM killer) are copied into `logs/journal/` about every
  30 s and at each cut, this boot only (a flight opened before the clock
  synchronized never pulls in earlier boots' history); the GUI's session
  heartbeat access lines are left out and counted. The Runtime API's events
  are copied as well ("Operator commands" below).
- **PX4 clock.** It keeps PX4's clock on UTC without GPS (`real`,
  `opti_track`): 5 s after the link connects, then every 30 s. A check that
  cannot read PX4's time (PX4's shell not answering yet after a reboot) is
  tried again after 2, 5 and 8 s while disarmed, then the 30 s rhythm
  resumes.
- **PX4 logs** ("PX4 logs on demand" below): listed at each cut, downloaded
  on request.
- **Runtime.** At every flight open and a few seconds after each process
  start, how the processes ran ("Runtime" below).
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
  - **Quiet idle flights** (split off while idle, not flown, nothing in the
    timeline but idle recording) count as pulled: they go first when storage
    is short, on every profile.
- **Power loss.** The Pi is powered off at the battery, so everything is
  written as it happens and fsynced: the active bag every 5 s and a stopped
  bag (its `metadata.yaml` included) at once, and a downloaded PX4 log before
  it is renamed into place and noted as pulled. Without the fsync, ext4 keeps
  a rename across a power loss but not the file's data, which leaves an empty
  file. At the next start the daemon closes the previous open flight as cut
  off and copies the journal its last copy did not reach (up to 30 s: the
  seconds before the power loss, an under-voltage or USB disconnect in the
  kernel log, a crashed daemon's traceback) from the boot it ran in: the
  boot id its journal cursor names, else its `boot_id`. The Pi's journal is
  persistent, so the previous boot's lines are still there; each log gets one
  marker line first ("the rest of boot ...'s journal"). It reindexes (`ros2 bag reindex`) any flight's bag that has recorded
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

## What a flight records

Beside the bag, the timeline and the PX4 logs, every flight of every profile
holds what an analysis needs without outside knowledge. `iii flight-data
verify` ("Verification" below) reports each part.

### Parameters

The configuration server (a boot-level entity) is the source of truth, not
`/parameter_events`. It publishes (`std_msgs/String` JSON, reliable,
transient local; `iii_drone_configuration.flight_record_feed`):

- `/configuration/configuration_server/active_set` (depth 1): the complete
  active set: every managed parameter value it holds in force, the set's
  reference (`parameter_set`), its source file and SHA-256, the tuning
  revision, the session and WAL position, the boot-only values pending a
  restart and when the server started. At its start and after every change.
- `/configuration/configuration_server/parameter_updates` (depth 200): one
  document per record of the tuning WAL, which every write goes through (the
  GUI's and CLI's Apply, the default-set sync, the MCP, other ROS service
  writes, snapshot loads, boot-only values and their confirmation after a
  cold restart): time, `source` (from the writer's operator id), kind
  (`committed`, `rejected`, `aborted`, `divergent`, `boot-confirmed`, ...)
  and per parameter `old`, `new` and `result`: `applied_live`,
  `saved_for_node_start` (no running node declares it), `pending_boot_only`,
  `boot_value_confirmed`, `rejected`, `aborted`.

The daemon writes the active set into `parameters/active.yaml` when a flight
opens (right after III boot, as soon as the server publishes) and notes it in
flight.yaml (`parameters`) and the timeline (`parameters_recorded`;
`parameters_pending_at_boot` when the server started in this flight with
values pending). Each update during the flight is a line of
`parameters/updates.jsonl` and a `parameter_updated` event; another set
selected without a WAL record (or a server restart) is an `active_set` line.
Updates from before the flight (the topic's history after a daemon restart)
are not the flight's. The MCP writes through the batch Apply as `iii-mcp`.
Both topics are recorded in the bag too.

PX4's parameters are in the flight's ULog: PX4's logger writes every used
parameter at the log's start (1,156 in a 12-08 log) and each change while it
logs; verify checks it once the log is pulled.

### Software

`iii deploy dev` reads the deploying tree before it sends anything
(`iii_drone_contracts.software_version`: the superproject commit, `git
describe --always --dirty`, the branch, every dirty path also inside
submodules, a short hash of the uncommitted content so that dirty trees can
be told apart, every submodule's commit, the lock file's hash and every
deviation from it) and, after the sync, writes the deployment stamp on the
Pi, `<workspace>/.iii-deployment/stamp.json` (plus `history.jsonl`): the
deployment (time, deploying host and user, the paths it synchronized, the
dirty components it left out, whether it built) and, per synchronized path,
the deployment it last came from (a deployment may send only some paths).
A cross-build writes `install/iii-build-stamp.json` with the tree it built,
which travels with the install. A dirty tree is recorded, never refused.
Dirty means a modified, staged or deleted tracked file, a submodule at
another commit than its gitlink, or an untracked file Git does not ignore
(the repository's and each submodule's `.gitignore`): local and generated
trees (build outputs, `cc_ws/src`, `rosbags/`, `data_analysis/`, ...) are
ignored, so they are never dirty paths.

At every flight open the daemon copies the stamp, the build stamp and the
installed packages' versions into flight.yaml (`software`, `source` is its
summary). Without a stamp it reads the workspace's git (SIM, the
devcontainer); otherwise `unknown (no deploy stamp)`. `iii system status`
shows it (`Software: ...`).

### Missions

At each mission start the daemon copies the catalog entry that runs, by its
content address (`/mission/status`: `active_entry_hash`, `catalog_hash`, the
specification's and behaviour trees' asset ids), from the installed catalog
into `missions/<catalog id>/` once per flight (`<catalog id>@<hash>` for
other content of the same id later in the flight): `mission.yaml` (ids,
hashes, the catalog entry, each asset's id, kind and file) and each file at
its logical name, checked against its address. `mission_started` names the
entry and catalog hashes.

### Resources

The daemon samples the runtime host once a second into `resources.jsonl`:
CPU total and per core, load, memory, SoC temperature, the firmware's
throttling and under-voltage bits (sysfs `get_throttled` every sample,
`vcgencmd get_throttled` with the bits since boot every 30 s), disk free,
and per III process (each entity and service with its descendants, the
daemon, the recorder, the PX4 link, the Runtime API) CPU, resident
memory and threads. Everything comes from `/proc` and `/sys`; the process tree is
rebuilt every 10 s. Each sample carries its own cost (`monitor_ms`). On the
Pi 5 under the 12-09 load (46 % CPU, 28 III processes) the monitor took
0.63 % of one core: 6.3 ms per sample on average, 32 ms for a sample with a
vcgencmd call.

### Runtime

The software says which code was installed, not how the processes were
started. On 2026-12-11 the charger/gripper driver on an integration clone ran
at 95 % of a core: its system daemon had been started before a setup change,
still handed every process the Python debugger ports and launched the driver
without the coarse clock remap. `resources.jsonl` showed the 95 %, but nothing
in the record said why; it took a live process inspection. Every flight now
records:

- flight.yaml `runtime` (`flight_data/runtime_record.py` in Supervision): the
  system daemon's pid and start, its setup drift (whether its env files,
  `setup/` and its loaded code still match its start; [Supervision and
  process management](supervision-and-process-management.md), "Setup
  drift"), its environment and the node log levels it gives
  (`<NODE>_LOG_LEVEL`; a node without one logs at `info`), and the debugger
  ports when any are set; `boot_id`;
- `processes.jsonl`: one line per process snapshot, at every flight open for
  every process III runs and 5 s after each process start or respawn (once
  its launch has started its nodes): `t`, `name`, `reason`, `pid`, `argv`,
  `env` and its `descendants` (each with `pid`, `argv` and only the
  variables that differ from its parent, `env_changed`, `env_removed`).

Only allow-listed variables are recorded: the `III_`, `ROS_`, `RMW_`,
`FASTDDS_`, `FASTRTPS_`, `CYCLONEDDS_`, `GZ_`, `PX4_` and `COLCON_` names,
`*_LOG_LEVEL`, `*_DEBUG_PORT` and a few named ones (`SIMULATION`,
`CONFIG_BASE_DIR`, `PYTHONPATH`, `AMENT_PREFIX_PATH`, `LD_PRELOAD`, ...).
A name that looks like a secret (`TOKEN`, `SECRET`, `PASSWORD`, ...) is
never recorded, and a command line argument after an option naming one is
masked. The cost is a few milliseconds at each flight open and process
start (`/proc/<pid>/{cmdline,environ}` of 30-60 processes and one scan of
`/proc/*/stat`), nothing in between.

The node log levels matter: the devcontainer's `setup/node_log_levels.bash`
runs the maneuver controller, trajectory generator, mission executor,
behaviour trees and PX4 modes at `debug`; a Pi's `/etc/iii/runtime.env` sets
none, so they log at `info` on `real`, `opti_track` and `hil`. A SIM
investigation that leans on DEBUG lines has no such lines on the aircraft
([Logging conventions](logging-conventions.md) section 1).

### Time base

Everything on a Pi is stamped with its wall clock (`CLOCK_REALTIME`): the
node logs (rcutils, epoch seconds), the journal (ISO, microseconds), the
timeline (ISO, milliseconds), the bag's receive times, `resources.jsonl` and
`processes.jsonl`. They align to about a millisecond. A flight opened before
chrony synchronized the clock is re-dated (`clock_corrected_seconds`) but its
bag stamps and node log lines keep the stale clock ("Flights" above).

PX4's messages carry PX4's own time (`timestamp`, microseconds since PX4's
boot) in the bag and in the ULog alike: the bag's receive time minus a
`/fmu/out/*` message's `timestamp` is the offset from PX4's clock to the
wall clock: over the 12-08 flight 15-23-38Z (`real`, 21,316 samples of
`/fmu/out/vehicle_local_position`) it varied by 7.6 ms between its 5th and
95th percentile, its minimum (the transport delay's floor) 7 ms below the
median. Take the median of that topic; it places every ULog sample on the
logs' and the timeline's time line. The ULog's own UTC (`vehicle_gps_position`
or PX4's clock, which the daemon sets without GPS: `px4_clock_set`) agrees to
about a second.

On `sim` the nodes run on simulation time: `/rosout`'s `Log.stamp` and the
references' stamps are simulation time, while `output.log` lines and the bag's
receive times are wall time. Align SIM data by the receive time or the
console line ([Runtime launch and node graph](runtime-launch-and-node-graph.md),
"Clocks in SIM").

**Time sources in the field** (no RTC battery, no network): the Pi's chrony
(`deployment/ansible/roles/time`, `/etc/chrony/conf.d/iii-time.conf`) takes
PX4's GPS UTC through its SHM reference clock (`refclock SHM 2`, refid
`PX4G`): the system daemon (`flight_data/gps_time.py`, profiles `real` and
`opti_track`) writes one sample a second from `/fmu/out/vehicle_gps_position`
while the GPS has a 3D fix (`time_utc_usec` plus the publication delay,
against the middleware's reception time), nothing otherwise; the daemon's
status shows it (`gps_time`: `feeding`, `no_fix`, `unavailable`). Its second
source is the ground computer on the Ethernet link (`server 10.42.0.1`),
which `scripts/install_gc.py` configures to serve `10.42.0.0/24` at a low
priority (`/etc/chrony/conf.d/iii-aircraft-link.conf`: `allow`, `local
stratum 10 orphan`; `--skip-chrony` leaves it).

### Recorder cost

Recording every topic is about 1,300-1,450 messages/s in flight (12-08:
about 135 topics, 70 % of the messages PX4's ten 100 Hz `/fmu/out` topics)
but only 100-170 KiB/s. The recorder's CPU therefore goes with the messages,
not the bytes. Replaying the 12-08 flight 14-36-17Z into each recorder setting
(devcontainer, x86; [the measurements](pi-cpu-load-2026-12-09.md)):

| Setting | Recorder CPU (% of one core) | Messages recorded |
|---|---|---|
| `ros2 bag record`, `zstd_fast`, discovery every 100 ms (12-08) | 29.5-33.8 | 134,000-134,300 |
| the same, discovery every 0.5-1 s | 25.4-30.5 | 134,000-134,300 |
| `fastwrite` (no chunks, no compression) | 32.4 | 134,250 |
| `none` (chunks with CRCs, no compression) | 38.8 | 134,000 |
| `flight_recorder` (events executor), `zstd_fast`, 100 ms | 7.9-10.5 | 134,580-134,800 |

- **Compression costs next to nothing** at this rate (zstd's fastest level
  on about 220 KiB/s) and halves the bag, so the `zstd_fast` preset stays.
- **Discovery stays at 100 ms** (`ros2 bag record`'s default; given to
  `flight_recorder` explicitly, whose node parameter defaults to 1 ms). A
  slower look saved about 4 % of a core on `ros2 bag record` but nothing
  measurable on the events executor, and a topic that appears later must be
  subscribed before it publishes: `/mission/behavior_tree/powerline_waypoints`
  sends one volatile message per mission, 2.3-3.2 s after it appears (12-08).
- **The executor is most of the cost.** `ros2 bag record` runs the recorder
  on a single-threaded executor, which waits over all ~135 subscriptions for
  every message. `flight_recorder` runs the same `rosbag2_transport::Recorder`
  (same options, same bag, same log lines) on the events executor, which
  takes each message as its own event. SIGINT or SIGTERM stops it as `ros2
  bag record` stops: the recorder writes its cache and `metadata.yaml`
  before ROS shuts down.
- `/sensor/mmwave/points` is exactly the x, y, z of `/sensor/mmwave/points_full`
  (same stamp and frame; all 17,243 pairs of 14-36-17Z), but it is 2 % of the
  messages and the topic `pl_mapper` and `iii viz play` consume: both stay.

### Transport loss

rosbag2 counts the samples the middleware reports lost to the recorder's
subscriptions and logged one total at the end of each recording ("Number of
messages lost on the transport layer: N", WARN), naming the topics only at
DEBUG. `flight_recorder` reads every subscription's cumulative lost count
about once a second and at the end, and logs one line per topic that lost
samples, then the total in place of rosbag2's
(`src/utils/flight_recorder/transport_loss.hpp` in iii_drone_core):

| Line | Level | Meaning |
|---|---|---|
| `... on '<topic>' (reliable, at a publisher match): N` | INFO | Samples published before the subscription matched. Fast DDS 2.14 treats a reliable publisher's history as owed to a newly matched subscription; when the publisher replaces the oldest of those samples before the recorder fetched it, the next heartbeat counts it lost. Not a gap in the recording; not in the total. A loss within 5 s of the topic appearing or its publisher count rising counts here. |
| `... on '<topic>' (best effort): N` | INFO | A best-effort sample that did not arrive (not resent by design). A recording-completeness figure. |
| `... on '<topic>' (reliable): N while recording` | WARN | The publisher dropped samples from its history before the recorder took them: a gap in the recording. The recorder lagged or the publisher's history is too short. |
| `Number of messages lost on the transport layer: N (reliable topics R, best-effort topics B; not counted: H ...)` | WARN if R > 0, else INFO | N = R + B. The endurance and rehearsal tools sum N as the recording-loss metric. |

Where it comes from (N70, 2026-12-12; soak item S002): with the recorder's
logger at DEBUG on the workstation SIM, 30 recordings of 20 s each with the stack idle
lost samples in 11, every one 3-352 ms after the topic's subscription:
`/clock` (reliable volatile, 250 Hz), `/mission/modes/<mode>/status` and
`/simulation/ground_truth/conductors/geometry` (reliable transient-local,
keep-last 1, 2-10 Hz; the mode statuses get it from Fast DDS's system-default
QoS), 1 each, and once 2,986 on
`/simulation/ground_truth/mmwave/conductor_labels` at its match. That is the
"1" most SIM flights showed and the thousands of a few int2 flights. Real
flights showed 1-25 per bag on 12-08, with 107 and 178 in two bags; the
per-topic lines now say which of these were gaps. With the report on the
same SIM (20 such recordings and 5 boot-to-shutdown flights), 6 recordings
lost samples, all at a match (`/mission/status`, the mode statuses, and 2 on
`/rosout` while the nodes started), with no WARN and the recorder's CPU
unchanged (median 18 % of a core with the stack idle).

### Operator commands

The Runtime API appends its events to
`$III_RUNTIME_SESSION_LOG_ROOT/sessions/<session>/runtime-api.jsonl`
(rotated at 20 MB, the newest 50 sessions kept) and names the session's
boot and process in `session.json` beside it (`boot_id`, `pid`,
`monotonic_ns`). The daemon copies the new lines of this boot's sessions
(in their start order; a session of another boot never) into
`logs/runtime_api/events.jsonl` every 5 s and at each cut, from one read
position for the whole tree (`flight-data/.runtime_events.cursor`) carried
across cuts and daemon restarts: every line is copied once, into the flight
open when it is copied, with no search by time (on 2026-12-14 a first copy
that searched the previous boot's session by the new flight's stale start
copied all of it again into the 11:01 and 13:51 records). A daemon start
copies what the previous boot's last copy left into that boot's cut-off
flight. The daemon
writes each command decision and result into the timeline
(`operator_command`, `operator_command_result`, with the source: `gui`,
`cli`, `mcp`, ...; and the `requester`, "Requests" below).

### Custom operation results

A custom operation's result passes three hops, each with a line of its own in
the flight record, so a late result shows where it waited:

1. Core: `<operation> succeeded after <s> s` (or `failed`), in
   `logs/maneuver_controller/output.log`, when the maneuver ends;
2. the Custom Operation: `Custom operation '<operation>' succeeded after <s> s
   (maneuver request <id>)`, in `logs/custom_operation/output.log`, when it
   sends its action result (after keeping Core's terminal hold, at most
   0.5 s);
3. the Runtime API (the GUI's operations): `Custom operation <operation>
   succeeded after <s> s (operation <id>, request <id>)`, in
   `logs/journal/runtime_api.log`, when the result reaches it and the GUI's
   operation status turns terminal (a WARNING for `failed` or `cancelled`,
   with the error).

A refusal or failure carries Core's stable reason code as one
`[reason_code=<CODE>]` in each of these lines (Core's `failed after <s> s
[reason_code=...]`, the Custom Operation's and the Runtime API's `failed after
... [reason_code=...]`), so `grep -r reason_code=TARGET_TOO_CLOSE_TO_CONDUCTOR
logs/` finds every such refusal of a flight whatever its wording. The codes:
[maneuver action lifecycle contract](maneuver-action-lifecycle-contract.md),
section "Refusal and Failure Reason Codes".

The MCP's goal records (`operation.goal_status`, and each leg's step in a
deploy workflow's `status.json`) carry `completed_at`, the time the result
reached the MCP (a fly leg's wait spins for the result, so it takes it on
arrival). SIM, int1, 2026-12-12 (N86, 26 legs after the fix): Core to the
Custom Operation 1.0-4.8 ms; the Custom Operation to the Runtime API 2.8-13.6
ms; to the deploy workflow's MCP 1.4-10.3 ms.

### Requests

Every request that can stop or change the running system or the vehicle
names who asked, so a flight's record says why its system stopped or what
changed it (a shutdown that stopped a deploy-workflow leg in flight on int1,
2026-12-12, had only `flight_closed: shutdown` and the daemon's `Shutting down
system...`).

**The requester** (`iii_drone_contracts.requester`) is the client kind
(`cli`, `gui`, `mcp`, `runtime_api`, `autoboot`, `recovery`, `deploy`,
`provision`, `script`, `unknown`), the user, the host, the pid and the
command line (secrets masked: the value after `--token`, `--password` and
similar options and `NAME=value` pairs naming one), the parent process, and
where they apply the MCP tool and its call id (`tool`, `call_id`), the
Runtime API client label, address and request id (`client`, `address`,
`request_id`, `via: runtime_api`) and the process that started this one
(`origin`: the MCP tool call that ran a CLI command). The system daemon adds
the process on the other end of its socket as the kernel names it
(`SO_PEERCRED`: pid, uid, command line, parent), so a request of a script or
an older client is attributed too (`peer` when it is not the process that
claims to ask, e.g. the Runtime API relaying the GUI).

| Who asks | How it is named |
| --- | --- |
| `iii system ...` on the runtime host | the CLI's process (kind `cli`; `mcp` with the tool and call id when an MCP tool ran it) |
| GUI | the Runtime API relays it: kind `gui`, client `iii-gc-v2-browser`, the ground computer's address, the request id |
| CLI from a ground computer, MCP Runtime API commands | the `X-III-Requester` header (the client's own process), relayed by the Runtime API with its address and request id |
| MCP tools that act past the daemon (PX4 commands, custom operations, mission modes, the gripper, ROS services) | the tool call names itself to the daemon (`record_request`): `system_request` `started`, then `system_request_result` with the tool's outcome; read-only tools are not recorded |
| `iii payload gripper close`, `open`, `open --bench` | the CLI names the gripper command to the local daemon the same way |
| Auto-boot, automatic recovery | the daemon itself (kind `autoboot`, `recovery`) |
| `iii system daemon stop`, `restart`, the Runtime API's daemon restart | announced to the daemon first (`lifecycle_check` with `announce`): `system_request` (`daemon_stop`, `daemon_restart`), the daemon's stop line and the closing flight's `flight_closed` name the requester |
| `iii deploy dev`, `iii deploy missions`, `iii host provision` | announced over SSH before the restart (kind `deploy`, `provision`; this computer's user, host and command line; provisioning's announcement holds for 30 min, its playbook restarts later) |

A daemon stop that nobody announced (systemd, a direct `systemctl`, a kill)
logs `received signal SIGTERM; stopping (no client announced this stop: ...)`.

**In the daemon's log** (the journal, copied into `logs/journal/`) each
request is one INFO line when it starts, with its operation id, arguments and
requester, and one line when it ends (INFO done, WARN failed); a refused
request is one WARN line:

```text
request shutdown (operation 3f2a9c..., force=True) from cli iii@int1 pid 4242 "/home/iii/.local/bin/iii system shutdown" (parent 4100 bash run_w7.sh)
request shutdown (operation 3f2a9c...) done: ok in 6.3 s
request boot (operation cli-71b0..., profile=real) from gui via runtime_api (client iii-gc-v2-browser, address 10.0.0.5, request_id cli-71b0...)
action px4 (operation mcp-0c1d..., command=land) from mcp tool px4 iii@int1 pid 812 "python3 -m iii_drone_mcp.mcp_server" call mcp-0c1d...
```

**In the Runtime API's log** each command decision names the requester after
the client; for a lifecycle command its request id is the daemon's operation
id (`runtime.system_start`: `<request id>-boot` and `-start`), so the two
lines join:

```text
command accepted: runtime.shutdown (request cli-71b0..., client remote-cli, by cli from 10.0.0.7 ffn@field-laptop pid 33 "/home/ffn/.local/bin/iii system shutdown")
```

**In the timeline**: `system_request` when the request starts (a boot's in
the flight it opens), `system_request_result` when it ends (a shutdown's
flight ends before: its `flight_closed` names the operation and the
requester), `operator_command` with the `requester` for a Runtime API
decision.

On `real`, `opti_track` and `hil` the daemon logs to the journal, which every
flight copies; in the SIM devcontainer the daemon's own log is
`runtime/system_manager.log` and only the timeline events are in the flight.

### Message definitions

rosbag2's own definition lookup (Jazzy) finds none for the types an action
generates (`*/_action/feedback`, `*/_action/status`: "Message definition ...
not found", a WARN per action topic at every recording start), and such topics could not be decoded
offline. `flight_recorder` (iii_drone_core) writes the bag through a
sequential writer that builds every definition the lookup leaves empty from
the installed `.msg` and `.action` files, so the MCAP itself carries a
complete `ros2msg` schema for every topic and the recorder logs no such
warning. After each bag stops the daemon also writes
`rosbag_definitions.json` beside it: every recorded type's complete
definition, for bags recorded without `flight_recorder` (`ros2 bag record`)
and older flights.

The charger/gripper types moved on 2026-12-10 from `iii_drone_interfaces` to
`magnetic_charger_gripper_interfaces` (the public driver repository,
`docs/charger-gripper-safety.md` section 8) with identical fields. Flights
recorded before name the old types (`iii_drone_interfaces/msg/GripperStatus`,
`ChargerStatus`, `ChargerOperatingMode`, `GripperCommandState`): their data
deserializes with the new types (the wire layout is the same), so map the
type name when reading such a bag by type name (`testing/ros2_bag_export.py`
does); `ros2 bag play` skips those topics with a warning.

### Recording health

`iii_drone_contracts.flight_record.recording_health` judges the recording
once a second: an open flight while III is booted, the recorder running (not
stopped at the disk floor), at least 5 GB free, and each of the manifest's
`required_topics` (`/fmu/out/vehicle_local_position`, `/mission/status`)
delivering within 3 s and subscribed by the recorder. On `real` and
`opti_track` an unhealthy recording holds arming at III's arming authority
(`system_daemon/recording`, with the reasons; `recording_unhealthy` in the
timeline), never while a mission or custom operation runs (a disarm on the
cable must be followed by an arm to leave it). `iii flight-data status`
shows it on every profile.

### Verification

`iii flight-data verify [<flight>|--all|--since]` checks each record here
(`iii_drone_contracts.flight_record.verify_flight`), part by part, OK, WARN
or FAIL: the record, `software`, `parameters` (every value, set, hash,
revision), `parameter updates` (one line per event), `PX4 parameters` (in
the ULog), `bag definitions` (every topic decodes offline), `missions`
(content hash and every file at its address), `resources` (about 1 Hz over
the flight; throttling or under-voltage is a WARN), `logs` (every process the
flight saw) and the journal, `runtime` (the daemon's start, setup drift and
log levels, and a command line for every process the flight saw; a changed
setup or debugger ports in the environment are a WARN), plus the rosbag and PX4 log lines of `pull`. A
flight on the host not pulled here, flown or not, is a FAIL naming `pull
--all`. Any FAIL fails the command; `pull` ends with the same report and
names the closed flights it left on the host. A pre-flight check can run the
same functions on the open flight (`open_flight=True`).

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
iii flight-data px4-logs
iii flight-data pull --px4-log latest-flown
iii flight-data pull --px4-log 12 --px4-log 2026-12-04T14:06:04Z
```

## The PX4 link

`mavsdk_server` runs as its own unit, `iii-px4-link.service`, on the MAVLink
endpoint of the profile, serving gRPC on `127.0.0.1:50051`. It keeps running
through daemon and Runtime API restarts. The system daemon (flight data,
clock, PX4 logs) and the Runtime API (flight commands, GUI telemetry,
parameters) are both clients of it.

No client subscribes to `core.connection_state()`. `mavsdk_server` (MAVSDK
3.17) never drops a connection-state subscription, not even after its client
is gone: the handler keeps one gRPC thread blocked for the server's lifetime,
and at every PX4 discovery, every heartbeat timeout and every new
connection-state subscription the server queues one callback per
subscription it ever had. Every client start added one, and so did every
Runtime API connection attempt while PX4 was away (an attempt timed out every
12 s and opened a fresh System): on the workstation's integration clones a
link up for two days held 181 and 8,261 threads, one PX4 heartbeat timeout
queued 7,800 callbacks at once, and the queue (100 entries, one thread for
every client) overflowed. An overflow drops whatever else is queued: telemetry
samples and command results alike (MAVSDK hands an arm, land or hold result to
the client through the same queue; a dropped one never returns).

The clients take PX4's liveness from its heartbeat instead:
`telemetry.armed()` streams once per HEARTBEAT of the autopilot, and the
server drops that subscription at its first write after the client is gone.
No sample for 3 s (the server's own heartbeat timeout) marks the link
disconnected; the next one connects it again. One System lives until its
gRPC streams end (the server went away), whatever PX4 does. The clients and
their streams:

| Client | Streams | Since 2026-12-12 |
|---|---|---|
| System daemon (`Px4Link`) | `armed` (the heartbeat), `landed_state`, `gps_info` | in air from the landed state, as MAVSDK derives it: one stream less |
| Runtime API (`PersistentPx4CommandAdapter`) | `armed` (the heartbeat), `flight_mode`, `in_air`, `health` | one System until the server goes away; each MAVSDK call (arm, takeoff, land, hold, reboot, a parameter read or write) waits at most 15 s for its result, then fails with "no result from the PX4 link within 15.0 s; PX4 may have acted on it, check the vehicle state" |
| MCP tools (short-lived) | `armed` (one heartbeat), snapshots | unchanged |

**What a flight record shows** about the link (`flight_data.mavsdk_streams`,
shared by both clients; their journals are in `logs/journal/`):

- each client's streams at INFO when it starts following a System
  (`PX4 link client system_daemon: following armed, landed_state, gps_info on
  127.0.0.1:50051 (PX4 heartbeat timeout 3.0 s; no connection-state
  subscription)`);
- a PX4 heartbeat loss at WARN with the time and its consequence, the return
  at INFO with how long it was missing;
- a stream that was silent for 2 s (but less than the 3 s heartbeat
  timeout: a longer silence is a link loss, and the server hands over a few
  samples at once when it rediscovers PX4) and then delivered 3 samples within
  0.25 s: WARN `PX4 link client <client>: stream <stream> delivered 3 samples
  within <s> after <gap> without one: they were held back between PX4 and
  this client ...`: by mavsdk_server's callback queue or the host's CPU, or
  by the client's own loop when its loop warning comes with it; a PX4 that
  was only quiet resumes at its rate and is no burst;
- the client's own event loop blocked for 1 s or more (a blocking call where
  the streams are read): WARN `PX4 link client <client>: its event loop was
  blocked for <s>`;
- these WARN lines repeat at most every 30 s per client and subject, with the
  count of the suppressed ones;
- `resources.jsonl`: the PX4 link's (`px4_link`) thread count every second
  (`threads`); a count that grows means streams the server never released;
- the daemon's status (`px4_link.streams`, `heartbeat_age_s`): samples, the
  longest gap and the held-back bursts per stream, the loop's longest block;
- `mavsdk_server`'s own `User callback queue slow` and `overflown` lines in
  `logs/journal/px4_link.log`, which the log budget counts.

`MAVSDK_CALLBACK_DEBUGGING=1` would name the slow callback's source line but
aborts the server on a callback over 1 s: never on an aircraft.

On the Pi the PX4 link restarts with each `iii deploy dev` and `iii host
provision`, which cleared the leak. Between deployments it grew by one per
daemon or Runtime API restart (a crash, a manual restart), and by one every
13 s while a Runtime API, started or reconnected after the link had found PX4,
waited for a PX4 that had gone away (a HIL SITL stopped between runs, a
flight controller off or rebooting): about 280 an hour, so a HIL Pi left in
that state for an evening would overflow the queue at PX4's next discovery,
and every later discovery or heartbeat timeout would drop callbacks again.

## Getting the data

```bash
iii flight-data list
iii flight-data pull --latest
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
- `cut [--note TEXT]`: close the open flight cleanly and open the next
  ("Operator cut" above): before a battery swap or switching off. Refused
  while armed, in the air or during a mission or custom operation.
- `px4-logs`: PX4's logs with id, close time, size, their flight or "no
  flight", on the host, here ("PX4 logs of no flight").
- `pull`: first has the daemon download the selected flights' PX4 logs still
  on PX4 (and the logs `--px4-log` names) onto the runtime host (refused unless the aircraft is disarmed and
  landed: the pull then copies nothing and says why; `--skip-px4-download`
  copies without them), then copies the flights to the same path under
  `flight-data/` here (`--latest`: the newest flown flight, and when the
  open flight has a takeoff it asks to cut it first at a terminal; `--cut`
  cuts it without asking, `--no-cut` never; a script is never asked; `--since`;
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
  bags, cut off), the III logs (node logs, journal), each PX4 log
  (pulled, still on PX4, missing) and the record's own parts ("Verification"
  above), each OK, WARN or FAIL; the closing `Result:` is a warning when
  anything is missing or cut off, and it names the closed flights left on the
  host (`pull --all` copies them, flown or not). Ctrl-C leaves a running PX4
  log download to finish on the runtime host.
- `verify`: each record here part by part ("Verification" above); any FAIL
  fails it.
- `clear`: deletes flights on the host after one confirmation that names
  every flight not here yet; never the open flight.

In SIM the devcontainer's `/home/iii/ws` is the checkout, so SIM flights land
directly in `flight-data/sim/`; `pull` there downloads the PX4 logs and
reports without copying.

The runtime host is `--host`, else the host stored with `iii host set`; with
neither, the SIM devcontainer's flights are already in this checkout. When
a `.local` name does not resolve, `iii flight-data` uses its last known
address like every other host command (`iii.host_resolution`: one note line,
SSH host-key checking kept strict through `HostKeyAlias`).
