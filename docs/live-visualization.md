# Live visualization and bag playback

Show selected topics live on the ground computer (the field laptop) over the
Wi-Fi link to the Pi, for example for perception tests on the ground before a
flight, and replay a pulled flight's bags with the same RViz views.

- **Profiles:** `iii viz` shows one *visualization profile* at a time.
- **On the Pi:** `iii viz start <profile>`, `iii viz stop` and
  `iii viz status`. The system daemon forwards only that profile's topics out
  of the stack's ROS domain. It is off by default.
- **On the laptop:** `iii viz open <profile>` opens RViz, and
  `iii viz play <flight> --profile <profile>` replays a pulled flight's bags.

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
every RViz display against the profile (topic and QoS).

| profile | for | topics |
| --- | --- | --- |
| `flight` | where the aircraft is and what it is commanded to do | `/tf`, `/tf_static` (the drone's pose is TF `world -> drone`; the stack publishes no pose or odometry message), trajectory generator `target_pose` and `trajectory_path`, maneuver controller `reference` (5 Hz) and `current_maneuver` (2 Hz), `/mission/status`, `/mission/custom_operation/mode_status` |
| `perception` | perception tests on the ground | TF, `/sensor/mmwave/points` (10 Hz), `/sensor/cable_camera/image_raw/compressed` (5 Hz), hough `cable_yaw_angle`, `powerline_direction_pose` (10 Hz), pl_mapper `points_est`, `transformed_points`, `projected_points` (10 Hz each) and `powerline` (5 Hz) |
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
- In SIM, `iii --runtime-target sim viz start <profile>` runs the same bridge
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
on the field laptop.

1. Preflight (read-only):

   ```bash
   iii --runtime-target real --host iii.local viz status
   ```

   This prints `Visualization forwarding: off (domain 42 -> 43; profiles: flight, perception, powerline)`.
   `iii system status` on the Pi prints the same line.

2. Start forwarding on the Pi:

   ```bash
   iii --runtime-target real --host iii.local viz start perception
   ```

   The command prints `Visualization forwarding: ON, profile perception
   (domain 42 -> 43)` and the forwarded topics with their limits. Starting
   another profile replaces the running one. The command is refused with the
   known profiles when the profile does not exist. It is refused with
   `ros-jazzy-domain-bridge` when the bridge is not installed: provision the
   Pi again.

3. Open RViz on the laptop:

   ```bash
   iii --runtime-target real --host iii.local viz open perception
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

   Success: the TF frames appear and the profile's displays show `OK`. For
   other messages:
   `./iii-dev exec env ROS_DOMAIN_ID=43 ros2 topic echo /mission/status`.

4. **Before flight:** close RViz and stop forwarding.

   ```bash
   iii --runtime-target real --host iii.local viz stop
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
iii viz play latest --profile flight
iii viz play 2026-12-04_10-12-40Z --profile perception --rate 0.5
iii viz play flight-data/real/2026-12-04/2026-12-04_10-12-40Z/rosbag_2 --profile flight
```

- `<flight>` is a flight id, `latest` (the newest flown flight here), or a
  flight folder or a single bag folder inside the checkout. The devcontainer
  sees only the checkout.
- A flight with several bag folders (`rosbag`, `rosbag_2`, … after a
  recorder restart) is played folder by folder, in the order `flight.yaml`
  lists them. A clock step between them never makes the player wait.
  `--bag rosbag_2` plays one folder. A folder without `metadata.yaml` is
  skipped and named: `ros2 bag reindex <folder>` repairs it.
- Only the profile's topics that the bag holds are played. Bags hold no
  images (the recording lists exclude them), so the perception view replays
  without the camera.
- The bags are played into a laptop-local domain (`III_VIZ_PLAYBACK_DOMAIN_ID`,
  default 44, localhost discovery only): no network is involved. RViz runs on
  the bag's clock (`--clock`, `use_sim_time`) and stays open when playback
  ends.
- `--loop` repeats each folder, `--rate` scales the speed, and `--delay`
  (default 3 s) waits before each folder so that RViz discovers the player.
  `--no-rviz` only plays. Ctrl-C stops the player in the container.

## Files and tests

- Daemon service: `iii_drone_supervision/visualization/` (`controller.py`,
  `bridge.py`, `profiles.py`) and `system_daemon.py` (`viz_start`,
  `viz_stop`, `viz_status`, `visualization` in `status`).
- CLI: `tools/III-Drone-CLI/iii/viz.py`. `start`, `stop` and `status` are
  routed to the runtime host like `iii system`. `open` and `play` run on the
  ground computer.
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
