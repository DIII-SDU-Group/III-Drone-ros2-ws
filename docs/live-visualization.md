# Live visualization and bag playback

Show selected topics live on the ground computer (the field laptop) over the
Wi-Fi link to the Pi, for example for perception tests on the ground before a
flight, and replay a pulled flight's bags with the same RViz views.

- **Profiles:** `iii viz` shows one *visualization profile* at a time.
- **On the Pi:** `iii viz start <profile>`, `iii viz stop` and
  `iii viz status`. The system daemon forwards only that profile's topics out
  of the stack's ROS domain. It is off by default.
- **On the laptop:** `iii viz open <profile>` opens RViz, and
  `iii viz play <flight>` replays a pulled flight under a terminal UI, with
  the site's true power-line structure.

**Authority boundary.** Forwarding never commands the aircraft, never touches
PX4, and never changes the stack's nodes or their DDS settings. It is
**not stopped at take-off**. Stop it before flight (`iii viz stop`), so that
the Pi's CPU and the Wi-Fi link serve only the flight.

## Profiles

The profiles are in III-Drone-Supervision, beside the rosbag recording
lists:

```
src/III-Drone-Supervision/config/visualization/<profile>.yaml        topics, QoS, rate limits
src/III-Drone-Supervision/config/visualization/rviz/<profile>.rviz   the RViz view
```

Each profile lists topics with the QoS that the visualization domain offers
and an optional `max_rate_hz`. The format is described in
`iii_drone_supervision/visualization/profiles.py`. Raw images are refused.
Images are forwarded only as their compressed transport
(`.../compressed`), and they and point clouds must have a rate limit. The
package tests check every topic name against the code that publishes it, and
every RViz display against the profile (topic and QoS). The views have the
Displays and Views panels only: RViz docks a Time panel beside them and its
row of time fields widened the left dock to about 980 px of the 1600 px
window (Panels → Time adds it back).

| profile | for | topics |
| --- | --- | --- |
| `flight` | where the aircraft is and what it is commanded to do | `/tf`, `/tf_static` (the drone's pose is TF `world -> drone`; the stack publishes no pose or odometry message), trajectory generator `target_pose` and `trajectory_path`, maneuver controller `reference` (5 Hz) and `current_maneuver` (2 Hz), `/mission/status`, `/mission/custom_operation/mode_status` |
| `perception` | perception tests on the ground | TF, `/sensor/mmwave/points` (10 Hz), `/sensor/cable_camera/image_raw/compressed` (5 Hz), hough `cable_yaw_angle`, `powerline_direction_pose` (10 Hz), pl_mapper `points_est`, `transformed_points`, `projected_points` (10 Hz each) and `powerline` (5 Hz), PX4 `/fmu/out/vehicle_local_position` (1 Hz, for the EKF origin of the [true structure](#true-power-line-structure)) |
| `powerline` | approach, landing and charging | TF, pl_mapper `points_est` and `powerline`, stored overview `stored_powerline_points` (1 Hz), `stored_powerline_pose`, `overview_status`, maneuver controller `target` and `target_pose` (the target line, 5 Hz), `/payload/charger_gripper/gripper_status` (5 Hz) |

The topics that RViz cannot draw (status messages, `reference`,
`powerline`) can be read in the visualization domain with `ros2 topic echo`.
hough_transformer publishes no image, only the yaw angle.

## How forwarding works

```
Pi: stack domain (ROS_DOMAIN_ID, 42)     viz domain (III_VIZ_DOMAIN_ID, 43)     laptop devcontainer
    stack nodes ──> viz_bridge ────────────────> profile topics ─── Wi-Fi ───> RViz (domain 43)
```

- `iii viz start <profile>` asks the system daemon (`viz_start` on its
  socket) to run the supervised service `viz_bridge`. The service restarts if
  it exits. Its output goes to the open flight's `logs/viz_bridge/output.log`.
  The service is not a graph service: `iii system start` and
  `iii system stop` leave it alone, and no node depends on it.
- The bridge reads the stack domain from the daemon's provisioned
  environment (`ROS_DOMAIN_ID` in `/etc/iii/runtime.env`), not from a fixed
  number. It forwards into `III_VIZ_DOMAIN_ID`, which `iii host provision`
  renders from `iii_viz_ros_domain_id` (default 43). The provisioning
  preflight refuses a visualization domain equal to the stack domain or to
  0, the OptiTrack lab domain.
- Topics without a rate limit go through ROS 2 `domain_bridge`
  (`ros-jazzy-domain-bridge`).
- Rate-limited topics go through the bridge's own rate limiter. It passes
  serialized messages through without decoding them, and it subscribes in
  the stack domain only while something subscribes to the topic on the
  laptop. Its stack subscription is best effort, so a stack publisher never
  waits for it.
- **The stack's DDS stays on the Pi.** The stack's discovery settings are
  unchanged, and the laptop joins only the visualization domain. DDS sends
  data only to matched readers, so only the forwarded topics cross the Wi-Fi
  link to the laptop.
- In SIM, `iii viz start <profile>` runs the same bridge
  in the devcontainer, from the SIM domain into 43.

## Live view before a flight

Firewall: the laptop must accept UDP from the Pi on the visualization
domain's ports. Fast DDS uses UDP `7400 + 250 × domain` to `+249`, so
domain 43 = UDP 18150–18399. With ufw active, RViz lists the topics but
receives no data until this is allowed, once per network:
`sudo ufw allow proto udp from <network>/24 to any port 18150:18399 comment 'iii viz domain 43'`
(2026-12-03: added for the ground station hotspot, 192.168.0.0/24).
`iii viz open` detects this case and prints the rule for the current
network (step 3). It never changes the firewall: run the rule yourself.

Prerequisites: the laptop is on the Pi's Wi-Fi, the system is booted on the
Pi (`iii system boot`), the devcontainer runs on the laptop
(`./iii-dev container up`), and you are logged in to the laptop's desktop
session. RViz runs in the devcontainer. It is not a simulation and is allowed
on the field laptop. The commands act on the Pi stored as this computer's host
(`iii host set <pi>`, or `--host <pi>` per command); `viz open` reads the
profile provisioned on it for the ground layers.

1. Preflight (read-only):

   ```bash
   iii viz status
   ```

   This prints `Visualization forwarding: off (domain 42 -> 43; profiles: flight, perception, powerline)`.
   `iii system status` on the Pi prints the same line.

2. Start forwarding on the Pi:

   ```bash
   iii viz start perception
   ```

   The command prints `Visualization forwarding: ON, profile perception
   (domain 42 -> 43)` and the forwarded topics with their limits. Starting
   another profile replaces the running one. The command is refused with the
   known profiles when the profile does not exist. It is refused with
   `ros-jazzy-domain-bridge` when the bridge is not installed: provision the
   Pi again.

3. Open RViz on the laptop:

   ```bash
   iii viz open perception
   ```

   This starts RViz detached in the devcontainer: visualization domain 43,
   the profile's RViz configuration, and unicast discovery to the Pi's
   address. It uses the `.local` name, else the last known address, else
   `--peer <IPv4>`. RViz's log in the container is
   `/tmp/iii-viz/rviz-<profile>-live.log`. The command first checks, without
   opening a window, that the container can open the laptop's X display. It
   refuses with `III_VIZ_DISPLAY_UNAVAILABLE` or `III_VIZ_NO_DISPLAY` when it
   cannot.

   After RViz starts, the command checks that data arrives. In the
   devcontainer, in the same domain and with the same unicast peer, it
   subscribes to the profile's topics with their QoS and waits up to 10 s
   (`--check-timeout`) for one message, usually the latched `/tf_static`.
   RViz stays open whatever the result. `--no-check` skips the check.

   | result | code | meaning and what to do |
   | --- | --- | --- |
   | OK | `III_VIZ_OPENED` | `Data check: messages arrive in domain 43 (...)`. |
   | warning (exit 10) | `III_VIZ_NO_DATA` | The profile's topics are discovered but no message arrives: inbound UDP from the Pi is likely blocked on the laptop. `Next:` prints the ufw rule for the visualization domain's port block and the laptop's network on the interface that reaches the Pi, for example `sudo ufw allow proto udp from 192.168.0.0/24 to any port 18150:18399 comment 'iii viz domain 43'`. Run it yourself, then `iii viz open` again. If ufw is not active (`systemctl is-active ufw` and `ENABLED=yes` in `/etc/ufw/ufw.conf`, both read without root), the warning says so and points at other firewalls and at the stack on the Pi (`iii system status`). |
   | warning (exit 10) | `III_VIZ_NOTHING_DISCOVERED` | No topic of the profile is discovered: forwarding is off on the Pi (`iii viz start <profile>`), the laptop is not on the Pi's network, the peer address is wrong (`--peer`), or the Pi's visualization domain differs (`III_VIZ_DOMAIN_ID`, `iii viz status`). With ufw active, the ufw rule is offered as well. |
   | warning (exit 10) | `III_VIZ_CHECK_FAILED` | The check itself did not run (for example ROS in the devcontainer). RViz is open; the data path is unknown. |

   `--json` keeps the check in `payload.data_check`: `status` (`data`,
   `no_data`, `nothing_discovered`, `check_failed`, `skipped`),
   `discovered`, `received`, `domain`, `port_range`, `peer`, `network`,
   `ufw_enabled` and `firewall_command`; the ufw rule is also the first
   `next_actions` entry, as an argument list.

   With the `perception` profile, the command also starts the ground layers
   (`ground_layers_node.py`, detached, log
   `/tmp/iii-viz/ground-layers-live.log`) in the same domain and with the
   same peer: the site's [true structure](#true-power-line-structure) and the
   stored overviews in `flight-data/<target>/overviews/`, placed through the
   forwarded EKF origin. They run on the laptop, never on the Pi. Running
   `iii viz open perception` again restarts them.

   Success: the TF frames appear and the profile's displays show `OK`. For
   other messages:
   `./iii-dev exec env ROS_DOMAIN_ID=43 ros2 topic echo /mission/status`.

4. **Before flight:** close RViz and stop forwarding.

   ```bash
   iii viz stop
   ```

   `iii system status` on the Pi then prints `Visualization forwarding: off`.

If the visualization domain was provisioned with a number other than 43, set
`III_VIZ_DOMAIN_ID` to it on the laptop before `iii viz open`.
`iii viz status` prints the Pi's number.

Stop conditions: stop forwarding if the Pi's CPU load rises noticeably with
it on (`iii system status`, the GUI) or if the Wi-Fi link to the GUI and QGC
becomes sluggish. The perception profile's Wi-Fi bandwidth has not been
measured on the Pi yet; measure it before relying on it in the field.

## Replaying a pulled flight

```bash
iii flight-data pull --latest              # into flight-data/<profile>/... (docs/flight-data.md)
iii viz play 2026-12-08_14-36-17Z          # replay view, terminal UI
iii viz play latest --start 500 --rate 0.5
iii viz play 2026-12-04_10-12-40Z --profile flight --no-tui
```

- `<flight>` is a flight id, `latest` (the newest flown flight here), or a
  flight folder or a single bag folder inside the checkout. The devcontainer
  sees only the checkout; from a git worktree of the workspace the main
  checkout's container is used.
- Everything runs in the devcontainer in a laptop-local domain
  (`III_VIZ_PLAYBACK_DOMAIN_ID`, default 44, localhost discovery only): no
  network is involved. A **replay session**
  (`iii_drone_supervision/visualization/replay_session.py`, logs in
  `/tmp/iii-viz/replay/logs/`) plays the bag folder on its own clock
  (`--clock`) and starts the bag's recorded static transforms
  (`bag_static_tf.py`), the [ground layers](#true-power-line-structure) on the
  bag's PX4 origin, and RViz on the bag's clock (`use_sim_time`).
  Starting `iii viz play` again stops the previous session first.
- **View:** without `--profile`, every profile's topics that the bag holds
  are played with the replay view (`rviz/replay.rviz`, fixed frame `world`,
  the camera follows the aircraft): radar points, mapper lines, direction,
  trajectory, the stored overview topic, the true structure (the SIM
  world's pylon meshes, yellow conductors, the satellite ground) and the
  stored overview files (cyan lines, magenta pylons). `--profile <p>` plays only that profile's topics
  with its view. Bags hold no images, so the perception view replays
  without the camera.
- **Terminal UI** (on a terminal, unless `--no-tui`): one bag folder
  (the first, or `--bag rosbag_2`); the session uses the player's services
  (pause, resume, seek, set_rate) and restarts the player only at the end of
  the bag. RViz stays open until you quit; `q` stops everything.

  | key | action |
  | --- | --- |
  | space | play / pause |
  | `r` | restart from `--start` |
  | ← → or `h` `l` | seek −10 s / +10 s |
  | `+` `-` `=` | rate up / down (0.125 to 8) / 1 |
  | `o` | loop on / off |
  | `n` `p`, `1`–`9` | next / previous / numbered timeline event |
  | `q` | quit |

  The status line shows the state, the bag time, the rate, the loop setting
  and the next event. The events (armed, takeoff, mission start and end,
  custom operations, gripper, landed, disarmed, errors) come from the
  flight's `timeline.jsonl` and are listed, numbered, when the replay starts.
- **Without the UI** (`--no-tui`, or not on a terminal): every bag folder is
  played once, in the order `flight.yaml` lists them, and RViz is started
  detached so that it stays open. `--no-rviz` only plays. A folder without
  `metadata.yaml` is skipped and named: `ros2 bag reindex <folder>` repairs it.
- `--start`/`--end` select a window (seconds into the bag), `--rate` scales
  the speed, `--loop` repeats, `--delay` (default 3 s) waits before the first
  playback so that RViz discovers the player. `--site`, `--no-truth`,
  `--overviews DIR` and `--datum-offset` control the ground layers.

## True power-line structure

The ground layers (`ground_layers_node.py`) draw the field site's true
conductors and pylons, as the SIM world models them, and the stored
overviews, in the stack's `world` frame:

- **What is drawn** (`/viz/ground/site_truth`):
  - the pylons: the world's own pylon mesh (`MESH_RESOURCE` markers), placed,
    turned and scaled as the world places each `PylonAligned*` node, in the
    world's pylon colour;
  - the conductors: the world's conductor geometry, one cylinder per pair of
    consecutive `conductors.yaml` samples with the true radius (12.5 mm),
    extended by the radius at both ends, exactly the SIM's conductor collision
    cylinders. They are yellow (the SIM draws them near black) and thin: at
    25 mm they flicker at a distance, as a real conductor would;
  - the ground: the world's ground quad (where the collision mesh puts it, the
    surface the SIM aircraft stands on) with its satellite image, self-lit;
  - labels and a caption with the field alignment and the datum offset.

  The photogrammetry terrain of the SIM world (185 000 triangles with a
  10 000 × 10 000 px texture) is left out.
- **Site file** (shared, versioned):
  `deployment/sites/hca/powerline_truth.yaml`, the HCA airport site (2
  pylons, 4 conductors), WGS84 latitude/longitude plus an altitude whose
  datum the file states (`vertical_datum`), and its meshes in
  `deployment/sites/hca/meshes/`: `pylon.stl`, `ground.dae` and
  `ground.jpg`. Each pylon's and the ground's `mesh` entry gives the mesh
  file (relative to the site file), the WGS84 position of the mesh frame's
  origin, its yaw (counterclockwise from east) and its scale; the layers
  project them like the conductors, so the field alignment and the datum
  offset move the meshes as well.
- **Mesh paths:** the node resolves each mesh file from the site file's
  location when it starts and publishes `file://` URIs. RViz and the node run
  in the same devcontainer of the ground computer, for `iii viz open` and
  `iii viz play` alike, so the URIs resolve there (under `/home/iii/ws`, or a
  worktree in it); the node logs a warning for a missing mesh file.
- **Shared module:**
  `src/III-Drone-Supervision/iii_drone_supervision/visualization/site_truth.py`
  (ROS-free): site and overview files, Gazebo ENU ↔ WGS84 (as gz-math),
  WGS84 ↔ `world` (as PX4 and the overview provider), the datum estimate and
  the field alignment. The replay tooling on the workstation ("digital twin",
  RViz plus Gazebo) reuses this module and this site file.
- **Regenerate** after the SIM world's conductors, pylons, ground or origin
  change:

  ```bash
  python3 scripts/workspace/extract_powerline_truth.py           # rewrite the site file and its meshes
  python3 scripts/workspace/extract_powerline_truth.py --check   # exit 1 when one is out of date
  ```

  It reads only (never modifies) the SIM assets in
  `src/III-Drone-Simulation/Gazebo-simulation-assets`: the world's
  `<spherical_coordinates>` and include pose, `conductors.yaml` (the same
  conductor samples the SIM radar and gripper use), the visual mesh
  `V1_world_slimmer.dae` (the `PylonAligned*` nodes' placement, geometry,
  colour and bounding boxes; the satellite image) and the collision mesh
  `V1_world_collisions_no_conductors.dae` (the ground quad's placement).
  From a worktree it uses the main checkout's assets.
- **Decimated pylon mesh.** Both pylons instance one geometry of 147 752
  triangles, half of whose edges are under 6 mm (bolts, fillets). The
  extractor writes a decimated copy, `pylon.stl` (vertex clustering on a
  1 cm grid, about 44 000 triangles, 2.2 MB); its bounding box matches the
  source to within a cell. Never edit the meshes by hand: rerun the
  extractor. `--check` compares the STL and the DAE byte for byte and the JPEG
  by its pixels (JPEG encoders differ in their bytes).
- **Projection:** through PX4's CURRENT EKF origin
  (`/fmu/out/vehicle_local_position` ref_lat/ref_lon/ref_alt), with PX4's
  azimuthal equidistant projection (R = 6371000 m), the overview provider's
  math. The layers are projected again whenever the origin changes, and
  republished every second (RViz clears markers when a replay jumps back).
- **Field alignment.** The SIM world's georeference is not the real site's:
  the two pylons captured with RTK on 2026-12-08 (stored pylon overview) lie
  9.70 m north and 22.92 m west of the SIM pylons, both within 0.09 m of
  that shift; the shifted conductors then match the four lines of the stored
  powerline overview within 0.3–1.0 m. The site file's `field_alignment`
  holds the shift and applies to `real` flights only (the SIM needs none).
  `--align-pylon-overview <pylon_overview.yaml>` re-measures it.
- **Vertical datum.** PX4's altitude is AMSL. The SIM world's 16.0 m
  elevation is approximately AMSL (not ellipsoidal): on 2026-12-08, PX4 put
  the aircraft standing on the ground at 16.06 m. `--datum-offset auto` (the
  default) estimates the offset from the aircraft standing on the ground
  (landed, from `vehicle_land_detected` or, live, from a still aircraft with
  the ground under it): PX4 altitude − 0.1 m clearance − the site's ground
  (15.97 m: the SIM world's ground quad at Gazebo z −0.03 m), the median of up
  to 60 samples at 2 Hz. It is −0.01 m in the 2026-12-08 14:36 bag. Until the aircraft has stood on the ground, the offset is 0 and
  the caption says "provisional". `--datum-offset <m>` sets it.
- **Calibration.** `deployment/sites/hca/calibration.yaml` (written by
  `tools/digital_twin/twin calibrate`, see
  [digital-twin-replay.md](digital-twin-replay.md)) holds the vertical offset,
  the residual across the line and the radar mount measured from the
  2026-12-08 flights.
- **Stored overviews** (separate layer): `powerline_overview.yaml` and
  `pylon_overview.yaml` from `--overviews DIR`, else `<flight>/overviews/`,
  else `flight-data/<profile>/overviews/`. The bag's own
  `stored_powerline_points` topic plays as well when it was recorded.

## Files and tests

- Daemon service: `iii_drone_supervision/visualization/` (`controller.py`,
  `bridge.py`, `profiles.py`) and `system_daemon.py` (`viz_start`,
  `viz_stop`, `viz_status`, `visualization` in `status`).
- CLI: `tools/III-Drone-CLI/iii/viz.py` and `viz_replay.py` (the terminal UI
  and the session command). `start`, `stop` and `status` are routed to the
  runtime host like `iii system`. `open` and `play` run on the ground computer.
- Ground side: `iii_drone_supervision/visualization/` `replay_session.py`,
  `ground_layers_node.py`, `site_truth.py`, `bag_static_tf.py`; the site
  file `deployment/sites/hca/powerline_truth.yaml` and its extractor
  `scripts/workspace/extract_powerline_truth.py`.
- Provisioning: `ros-jazzy-domain-bridge` in `iii_ros_packages` (a binary
  arm64 package, so nothing is built on the Pi), `iii_viz_ros_domain_id`, and
  `III_VIZ_DOMAIN_ID` in `runtime.env`.
- Tests:
  - `test_visualization_profiles.py`: profiles, topic names against the
    code, RViz configurations.
  - `test_visualization_controller.py`: the service, the daemon commands
    and the status.
  - `test_visualization_bridge.py`: a stand-in stack in one domain and the
    bridge with the perception profile. Only the profile's topics arrive,
    rate-limited.
  - CLI `test_viz.py`: routing, refusals and RViz launch commands, the
    data check's decisions and the Fast DDS port block, plus `viz play` of
    a generated two-folder MCAP flight and the data check against a
    stand-in publisher (latched data, a silent publisher, none) in the
    devcontainer. Run it on the laptop (`python3 -m pytest
    tools/III-Drone-CLI/test/test_viz.py`): the devcontainer tests use
    `docker exec` and skip inside the container.
  - `deployment/tests/test_developer_host.py`: the provisioning settings.
  - `test_site_truth.py` (Supervision): the projection against PX4's
    MapProjection vectors (the overview provider's test vectors, to 0.1 mm),
    Gazebo ENU ↔ WGS84, the site file against the SIM conductors and pylons,
    the conductor cylinders against the world's collision cylinders
    (`model.sdf`), the mesh poses through the projection (yaw, field
    alignment, datum) and the pylon STL placed on its bounding box,
    the field alignment, re-projection on an origin change, and the datum
    estimate on the 2026-12-08 14:36 pre-takeoff segment (skips without the
    bag).
  - `scripts/workspace/test_extract_powerline_truth.py`: the site file and
    its meshes are up to date, a known conductor sample and pylon
    round-trip through WGS84, every pylon of the world is in the site file
    once with the world's position, yaw and scale, the pylon mesh is the
    world's geometry decimated, the ground is the collision quad with the
    satellite texture.
  - CLI `test_viz_replay.py`: the terminal UI's keys against a fake player,
    timeline events, the session command. `test_viz.py`: `viz play` command
    lines, the live ground layers, and in the devcontainer a generated
    two-folder flight and a headless run of the pulled 2026-12-08 14:36
    flight (datum estimated, nothing left running).
