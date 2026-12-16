# Runtime Launch And Node Graph

## 1. Canonical Bringup Model

Canonical operational entrypoint is the III CLI (`iii`), backed by the supervision daemon and a launch-driven runtime graph.

Inside the SIM devcontainer or onboard Pi, `iii` operates on the local
runtime after sourcing its `setup/` profile. The [native ground-computer
install](ground-computer-installation.md) routes the same runtime command over
Docker to the matching SIM devcontainer or over SSH to a selected Pi. Native
GC routing checks CLI source identity before execution; `iii-dev` owns only
SIM/HIL stack composition and container helpers.

Operational sequence:
1. Environment profile is loaded from `setup/*.bash` (for example dev/sim profile).
2. `iii system boot` ensures the system daemon is running. On a provisioned
   Pi (`real`, `opti_track`, `hil`) the daemon boots by itself whenever it
   starts (steps 3 to 5, never the stack; see
   [auto-boot](supervision-and-process-management.md#8-auto-boot)), and
   `iii system boot` then only opens the tmux view.
3. The daemon resolves the selected profile from `iii_drone_supervision/system_spec.py`.
4. The daemon instantiates the canonical `LaunchDescription` through ROS 2 launch.
5. The daemon prepares the supervised processes of the same system
   specification and starts the **boot-level entities** (section 2.3): the
   configuration server `configuration_server`, the DDS agent
   `micro_ros_agent`, the arming authority `arming_authority` and, in
   `opti_track`, the pose relay `opti_track_pose_relay`. They run from now
   until `iii system shutdown`.
6. The CLI requests the tmux view model from `iii_drone_supervision/tmux_spec.py` and creates the operator session.
7. `iii system start` starts the stack services and performs lifecycle-style
   configure/activate control over managed nodes. It waits for the
   configuration server's and the agent's readiness but never starts, stops
   or restarts a boot-level entity; `iii system stop` leaves them running.

Important distinction:
- ROS 2 launch is the canonical source of process existence.
- The system daemon owns non-lifecycle supervised processes: the boot-level
  entities (`configuration_server`, `micro_ros_agent`, `arming_authority`,
  `opti_track_pose_relay`). The specification can also declare stack services
  (`scope="start"`); none is declared now. A direct `ros2 launch` of the
  system graph runs only the entities, none of these.
- The system daemon records flight data on every profile: one rosbag per flight,
  plus the flight's III and PX4 logs. There is no recorder node in the graph; see
  [Flight data](flight-data.md).
- The system daemon also owns live visualization forwarding (`iii viz start`,
  off by default): a supervised `domain_bridge` and rate limiter outside the
  managed graph. See [Live visualization](live-visualization.md).
- Supervision logic orchestrates lifecycle transitions and dependency ordering.
- tmux is an operator view derived from the system specification family, not the process-spawn source of truth.

Direct launch without the daemon remains available:

```bash
ros2 launch iii_drone_supervision system.launch.py profile:=sim
```

That path launches the same canonical launch graph (the entities only) but,
by design, none of the daemon-managed processes: no boot-level entity (the
configuration server, the DDS agent, the arming authority), no stack service,
no service readiness gates, socket control, lifecycle orchestration or tmux
automation. Without the configuration server the nodes keep the values of their
parameter file and nothing can be applied; without the arming authority PX4 arms
on its own checks. It is a development aid, not a way to run III: `iii system
boot` is. The system specification is the only launch description of the
stack; the former `iii_drone_core` `iii_drone.launch.py` is removed.

For real inspection operation, use the staged startup, manual overview capture,
mission, takeover, and shutdown sequence in the authoritative
[`field-inspection-operations.md`](field-inspection-operations.md). Direct ROS
launch and simulation fixture staging are not field operator procedures.

## 2. Launch Group Composition

The authoritative launch topology comes from the canonical system specification in:

- `src/III-Drone-Supervision/iii_drone_supervision/system_spec.py`
- `src/III-Drone-Supervision/launch/system.launch.py`

The model is organized as:

- `common entities`
  Present in the full profiles, for example configuration, payload, perception, control, and mission nodes. The reduced `opti_track` profile keeps only the subset listed in section 2.5.

- `common services`
  Daemon-owned non-lifecycle processes present in the selected profile
  (`SystemServiceSpec`). `scope="boot"` makes one a boot-level entity
  (`configuration_server`, `micro_ros_agent`, `arming_authority`,
  `opti_track_pose_relay`); `scope="start"` a stack service (none now).

- `profile entities`
  Present only in selected profiles, for example simulation sensor launch wrappers or hardware sensor nodes.

- `profile dependency overrides`
  Used where the same subsystem exists in both sim and real, but depends on different upstream entities.

Examples from the specification:

### 2.1 Common entities

- `/payload/charger_gripper/charger_gripper`
- `/perception/hough_transformer/hough_transformer`
- `/perception/pl_dir_computer/pl_dir_computer`
- `/perception/pl_mapper/pl_mapper`
- `/control/trajectory_generator/trajectory_generator`
- `/control/maneuver_controller/maneuver_controller`
- `/mission/powerline_overview_provider/powerline_overview_provider`
- `/mission/mission_executor/mission_executor`

### 2.2 Simulation profile entities

- managed TF simulation launch wrapper (`tf`)
- managed simulation asset launch wrapper (`sim_assets`)

**Clocks in SIM.** Every node entity runs with `use_sim_time` in `sim`
(`/clock` from Gazebo, published once the stack starts). Under load the
simulation, PX4 SITL with it, runs slower than real time, so:

- ages and timeouts that judge the simulated vehicle or world (PX4 sample
  freshness, gripper latch evidence, push, hold, take-off and release
  timeouts, the behavior trees' timeouts) use the node's ROS clock, i.e.
  simulation time. C++ code uses `iii_drone::utils::VehicleNow`
  (`iii_drone_core/utils/vehicle_clock.hpp`): simulation time under
  `use_sim_time`, the steady clock otherwise, so on the aircraft nothing
  changes. The mission executor passes its `use_sim_time` to the behavior
  tree node it creates (`iii_drone_mission/utils/sim_time.hpp`); the PX4 mode
  node keeps its clock, and its gripper and PX4 sample ages use the
  executor's clock (`ModeProvider::vehicle_clock`);
- the maneuver reference stream runs on ROS timers, so it follows `/clock`
  as well: its deadlines (delivery, continuity, the reference-loss stop and
  bounded recovery, ACK and claim ages, the controlled-stop trajectory) are
  measured in the node's ROS time (`iii_drone::control::maneuver::StreamClock`,
  a time type that cannot be mixed with a steady one), and the terminal and
  cancellation proofs of the maneuvers in vehicle time. Mission's wait for
  a bounded recovery that owns the stream before a dispatch uses the same
  ROS time. Service calls and other real I/O waits stay steady;
- liveness checks of real I/O (serial bytes, processes, the timers that poll a
  link) stay on the steady clock: the charger/gripper driver's link timers,
  and the simulated board's frame cadence, which stands for hardware.

Gazebo publishes `/clock` at every 4 ms physics step (250 Hz, bridged by
`sim_assets`' `clock_gz_bridge`). C++ nodes take every sample: the reference
stream stamps and judges in ROS time at up to 100 Hz, so its resolution stays
4 ms. A Python node handles each sample in Python, and that cost the
charger/gripper driver about 96 % of a core in SIM. Python nodes on simulation
time therefore read the coarse clock `/simulation/clock_coarse` instead
(`sim_assets`' `clock_throttle`: `/clock` passed on at most 25 times per
simulated second, a 40 ms step). Supervision remaps `/clock` for every
Python node entity in `sim`; `tf_sim` remaps its ground-truth broadcaster.
Their vehicle-time ages are 0.2 s and longer. PX4 SITL is unaffected: its
lockstep uses Gazebo's own clock.

In HIL the onboard nodes on the Pi run on wall time, so the Pi needs no
`/clock`. Its all-topics flight recorder was the only subscriber, and it
received 250 samples a second over the link; the `hil` recording manifest
now leaves `/clock` out (`/simulation/clock_coarse` is still recorded).

Behavior trees use `VehicleDelay` and `VehicleSleep` (vehicle time) instead of
BT.CPP's `Delay` and `Sleep` (wall time); a lint keeps it so. The MCP's waits on
the vehicle's progress read `/clock` in `sim` and `hil`
(`tools/III-Drone-MCP/README.md`, "Waits on the vehicle's progress"). The
CLI's waits are on processes and I/O only.

To test this, slow the simulation with CPU contention, not with Gazebo's
physics real-time factor. Lowering `real_time_factor` (`set_physics`) puts
PX4 SITL out of step with Gazebo: in two runs at 0.3x and 0.48x the vehicle
climbed to about 216 m in PX4's own modes. Contention keeps PX4 and Gazebo in
lockstep through `/clock`. Let the stack boot and start unloaded, because a
starved boot fails registration. Then restrict the devcontainer
(`docker update --cpuset-cpus <set> --cpus 3.5`) and run a busy loop on
the other cores. On a 32-core workstation, cores 0-23 with 3.5 CPUs plus
a busy loop on cores 24-31 held 0.49-0.55x, and reach-charge-leave completed.
Restore the container's limits afterwards.

### 2.3 Boot-level entities and stack services

Boot-level entities run whenever III is booted:

- `configuration_server` (III-Drone-Configuration): III's parameter authority,
  `/configuration/configuration_server/configuration_server`, a plain ROS 2
  node (not a lifecycle node); parameters can be read and written for the
  booted profile also while the stack is stopped
  ([Configuration system](configuration-system.md), section 5.1);
- `micro_ros_agent`: the one DDS agent (Micro XRCE-DDS) between PX4 and the
  stack;
- `arming_authority` (III-Drone-Mission): III's one PX4 arming check
  (section 7);
- `opti_track_pose_relay` (III-Drone-Core, `opti_track` only): the
  motion-capture pose relay, PX4's position source in the lab (section 2.5).
  It needs the agent, which is up from the boot as well.

The system manager (the daemon's runtime controller; its supervisor exists
exactly while III is booted) owns them:

- started at `iii system boot` (or the daemon's auto-boot on a provisioned
  Pi), stopped at `iii system shutdown` (a cold full
  `iii system restart` is a shutdown and a boot, so it restarts them too);
- `iii system start`, `stop` and warm `restart` leave them alone, and so do
  mission restarts. Named in `--select-nodes` (`iii system stop
  --select-nodes arming_authority`), or through `iii system service
  start|stop|restart <id>`, they are acted on;
- a start waits for the agent's readiness (PX4 on the agent) as before, in
  `opti_track` for the pose relay's (it forwards poses), and for the
  configuration server's (its 1 Hz heartbeat
  `/configuration/configuration_server/heartbeat`, published once its living
  set is loaded, its journal open and every service up): every entity whose
  nodes use III managed parameters depends on `configuration_server: ready`.
  A selected start waits for a boot-level entity it needs while that entity
  is still within its `ready_timeout_sec` of its start. A start never
  restarts a boot-level entity for its readiness. A
  boot-level entity stopped by hand is not waited for: the start reports it
  (`boot entity micro_ros_agent is not running; start it with 'iii system
  service start micro_ros_agent'`);
- monitored like every entity: the process (exit) and its heartbeat
  (`readiness_topics`). An exit restarts it after `restart_delay_sec` (2 s),
  doubling for each exit within 30 s of its start up to
  `restart_backoff_max_sec` (30 s); `arming_authority` is also restarted when
  its status heartbeat stays away for `health_restart_after_sec` (10 s: a
  hung process), `configuration_server` when its heartbeat stays away for
  15 s. A stop sends SIGTERM and waits `stop_timeout_sec` (20 s for the
  configuration server, which first finishes a write in progress) before
  SIGKILL. The agent has no heartbeat restart: it is unready whenever
  PX4 is absent; nor has the relay: it is unready whenever it does not
  forward (no motion capture, no calibration). Each exit and restart is logged in the entity's
  `output.log` and noted in the open flight's timeline (`node_stopped`,
  `node_started` with the reason);
- `iii system status` lists them under "Boot entities" with alive, ready,
  starts, exits and automatic restarts, and with an entity's own status when
  it declares one (`status_topic`; the relay's health: `forwarding: ok` or
  `not calibrated: <reason>; pose stream: ...`), which a not-ready reason also
  carries; they are not part of the flight
  stack (`iii px4 reboot` does not count them as "III running").

Boot-level entities are supervised processes, not lifecycle nodes; the
specification has no lifecycle-managed boot-level entity. A boot-level
entity uses no III managed parameters (section 8).

Stack services (`scope="start"`): none. The pose relay was one until it
became a boot-level entity, so that stopping the stack never cuts PX4's
position source in the lab.

In split-host HIL, `micro_ros_agent` owns the workstation PX4 SITL endpoint on
Pi UDP port 8890 and is the readiness gate for the mission graph. The physical
PX4 transport is deliberately not started in this profile: it is not part of
the virtual-flight proof and would consume Pi capacity. Real and OptiTrack
profiles own their physical PX4 transport separately: their agent listens on
Pi UDP port 8888 for the flight controller on the Ethernet link.

Every aircraft profile (`hil`, `real`, `opti_track`) runs the stack in the ROS
domain provisioned in `/etc/iii/runtime.env` (`iii_ros_domain_id`, default 42)
with Fast DDS over UDPv4. The agent creates PX4's DDS participant in the domain
that PX4's `UXRCE_DDS_DOM_ID` selects, so that parameter must equal the
provisioned domain. The onboard `setup/setup_*.bash` profiles import the same
settings.

### 2.4 Real profile entities

- managed TF real launch wrapper (`tf`)
- managed cable camera wrapper (`cable_camera`)
- `/sensor/mmwave/mmwave`

### 2.5 OptiTrack reduced profile

`opti_track` is a reduced flight-basics graph for the OptiTrack lab, where there
is no cable. It runs with and without the payload mounted:

- `tf`, `trajectory_generator`, `maneuver_controller`, `mission_executor`,
  and `custom_operation`
- boot-level entities: `configuration_server`, `micro_ros_agent` (UDP 8888),
  `arming_authority` and the motion-capture pose relay
  (`opti_track_pose_relay`)

There is no payload node, perception chain, overview provider, cable camera, or
mmWave node. The relay subscribes to the lab gateway's
`/body_splitter/body_<id>/pose` in the lab ROS domain (0) and publishes PX4
external vision on `/fmu/in/vehicle_visual_odometry` in the stack domain, but
only with a valid body-alignment calibration from its calibration file. Its
readiness is the heartbeat `/opti_track/pose_relay/fresh`, published only while
it forwards fresh poses, so `iii system start` waits for motion capture and a
calibration (up to 120 s) before the mission nodes.
The relay also sets PX4's EKF global origin once per flight-controller boot.
Its settings are host settings (`III_OPTI_TRACK_*`, `/etc/iii/opti_track.env`),
never managed parameters. The relay (III-Drone-Core), this graph
(III-Drone-Supervision) and the calibration file's writer (III-Drone-Runtime)
belong to those packages; see
[OptiTrack lab readiness](opti-track-lab-readiness.md) for the data flow, the
calibration and the lab facts.

### 2.6 Optional capability entities and degraded starts

Payload, perception, sensor, and overview entities are **optional**: each
provides a mission capability (`capability` in `system_spec.py`):

| Capability | `sim` | `real` | `hil` |
| --- | --- | --- | --- |
| `payload` | `charger_gripper` (the driver, against the simulated board of the `charger_gripper_board` boot service) | `charger_gripper` | none onboard (the workstation runs the driver and the simulated board) |
| `perception` | `sim_assets`, `hough_transformer`, `pl_dir_computer`, `pl_mapper` | `cable_camera`, `mmwave`, `hough_transformer`, `pl_dir_computer`, `pl_mapper` | `hough_transformer`, `pl_dir_computer`, `pl_mapper` |
| `overview` | `powerline_overview_provider`, `pylon_overview_provider` | same | same |

The control graph depends on none of them: `maneuver_controller` needs only
`trajectory_generator` and `tf`, `mission_executor` only `maneuver_controller`
(and `micro_ros_agent: ready`), and `custom_operation` activates through the
executor. A required entity may not depend on an optional one; the
specification refuses such a graph.

When an optional entity fails to configure or activate (a missing camera, a
radar or charger/gripper serial port that does not open, a transition that does
not answer within 30 s, a process that never offers its lifecycle services),
`iii system start` continues without it and without the optional entities that
depend on it, and still succeeds. The system is then **degraded**:

- `iii system status` (and the start summary) lists each degraded entity with
  its capability and reason, for example
  `cable_camera (perception): activate failed: the node returned FAILURE or
  ERROR (its log has the cause)` or
  `pl_mapper (perception): not started: needs mmwave, which did not come up`;
- `/supervision/system_health` stays `system_active` but reports
  `SYSTEM_STATE_DEGRADED` with one reason per entity, so the Runtime keeps
  missions, custom operations, and III Mission available;
- the mission executor watches the optional nodes' lifecycle states and
  refuses only the missions that declare the missing capability, with the
  reason (see [Mission and behavior layer](mission-and-behavior-layer.md),
  "Mission capabilities"). The field flight-basics missions need none.

An entity can also leave ACTIVE **after** a start, on its own: a wrapper whose
process exits or whose monitor topic goes quiet (the cable camera's
`image_raw` for 2 s, checked every second) deactivates itself, stops the
process and publishes why on `/supervision/process_health`. The daemon
recovers it automatically ([Supervision and process
management](supervision-and-process-management.md) section 10: attempts after
2, 4, 8, 16 and 30 s, then `failed`). The daemon also sees it without the
wrapper's report: it subscribes to every
managed node's `transition_event` (the cached state changes at once) and asks
every node for its state without blocking every 8 s (transition events are not
latched; this catches a missed one). Outside a lifecycle operation, an entity
wanted active whose node is not ACTIVE is then

- listed by `iii system status` with its real state, and among the degraded
  entities (optional) with the state, where it came from and its age, for
  example `cable_camera (perception): inactive (per event 12 s ago), not
  active as wanted`;
- `degraded` (optional) or `inactive` (required, so the system is not
  `active`) in the Runtime's system status and `/supervision/system_health`;
- recorded in the open flight (`node_not_active`, then the recovery events)
  and in the entity's log;
- recovered automatically; while it is down the system health is never ready
  and names the reason and the recovery attempt first.

If the automatic recovery gives up, `iii system restart --select-nodes
<entity>` brings it back. Before 2026-12-08 the daemon reported the state its
own last transition verified, so a camera wrapper that deactivated itself
stayed `active` in `iii system status` while the executor refused the
perception missions; until the automatic recovery, nothing brought it back.

A later `iii system start` (for example after plugging the camera in) retries
the degraded entities and clears them once they come up. This needs the
entity's node to return to Unconfigured or Inactive when its transition fails,
not to Finalized. The radar driver (`iwr6843aop_pub`) does: a configure or
activate that cannot open its serial ports, gets no `Done` from the radar, or
sees no frame returns FAILURE with the reason and port names in the `mmwave`
log, closes the ports, and the next start configures and activates it again
(the fork's README, "Lifecycle, failures and retries"). A radar stream that
stops while active (cable pulled) is logged, not retried: restart the entity
with `iii system restart --select-nodes mmwave`. A failing control
entity still fails the start as before. In `sim` everything comes up, so no
mission is refused; `opti_track` runs no optional entity.

## 3. Node Categories

### 3.1 Core Perception Nodes
- `hough_transformer`: image-based cable orientation extraction.
- `pl_dir_computer`: direction/orientation estimation fusion.
- `pl_mapper`: line mapping/stateful powerline estimate manager.

### 3.2 Core Control Nodes
- `trajectory_generator`: reference trajectory generation (jerk-bounded interpolation, the cable-takeoff quintic and the cable-aware A* + LLS planner).
- `maneuver_controller`: action servers for maneuver primitives and scheduling.
- `drone_frame_broadcaster`: publishes frame transform/heartbeat status.

### 3.3 Mission Nodes
- `mission_executor` (lifecycle): BT and mode orchestration.
- `powerline_overview_provider` (lifecycle): stores and serves powerline overviews.

### 3.4 Configuration Nodes
- `configuration_server`: Python configuration server, a plain node run as a
  boot-level entity (section 2.3), not a lifecycle node.
- `configuration_client`: operator/developer utility.

### 3.5 Supervision Nodes
- `system_daemon`: background system-manager process exposed over a Unix socket.
- `system_manager`: daemon-owned runtime controller using ROS 2 launch and supervision logic.
- `service_manager`: daemon-owned process control and readiness monitoring for services such as `micro_ros_agent`.
- `supervisor`: lifecycle dependency engine used internally by the system manager.
- `managed_node_wrapper`: lifecycle wrapper for external processes and nested launch fragments.

### 3.6 Ground Control
- GUI v2 frontend/proxy run on the ground-control computer without ROS/DDS.
- `iii-runtime-api` runs on the runtime host and bridges GUI/remote CLI
  requests to the III daemon, ROS graph, MAVLink/MAVSDK, logs, configuration,
  rosbag, and map/perception aggregators.
- `iii_gc` remains the legacy Tk GUI node for parity/reference and is not the
  GUI v2 runtime boundary.

## 4. Communication Patterns

System uses mixed ROS patterns:
- Actions for long-running maneuvers/supervision operations.
- Services for command/control and parameter management.
- Topics for state/telemetry/perception/control reference propagation.

Critical data links:
- PX4 odometry (`/fmu/out/vehicle_odometry`) into control/mission.
- PX4 FMU status (`/fmu/out/vehicle_status_v1`) as the `micro_ros_agent` readiness heartbeat.
- Perception outputs into maneuver logic and mission condition nodes.
- Configuration services consumed by almost all higher-level components.

## 5. Lifecycle And Bringup Pattern

The codebase uses both:
- ROS lifecycle nodes directly.
- Non-lifecycle processes wrapped into lifecycle-manageable wrappers by supervision layer.

Result:
- Unified lifecycle-oriented control semantics over heterogeneous node implementations.

At the process level, the canonical path is launch-driven:

- launch defines what exists
- the daemon tracks which launched processes are alive
- the daemon owns service processes that are not lifecycle nodes
- supervision logic decides which managed nodes may be configured/activated

When a lifecycle node's process dies and launch respawns it while the node is
meant to be active, the system daemon configures and activates the new
process again, as an automatic recovery attempt (a `recover` lifecycle
operation; [Supervision and process
management](supervision-and-process-management.md) section 10). Launch's
respawn delay follows the recovery backoff (2 s doubling to 30 s), so a
process that keeps crashing is not respawned every 2 s forever, and after 5
attempts in a row its recovery is `failed` and the health an error. A process
start or exit discards the supervisor's cached lifecycle state for that node,
so recovery always waits for the new process to report its own state rather
than trusting its predecessor's.

III C++ executables spin their nodes with `iii_drone::utils::MultiThreadedExecutor`
(`iii_drone_core/utils/multi_threaded_executor.hpp`), not rclcpp's
`MultiThreadedExecutor`. On Jazzy the upstream executor can permanently drop a
mutually exclusive callback group, including a node's default group with its
lifecycle services and timers, from its wait set
([ros2/rclcpp#3240](https://github.com/ros2/rclcpp/issues/3240)). The III
executor requests the rebuild that restores the group directly after every
mutually exclusive callback. Use it for new multi-threaded III executables.

Entities may be created and destroyed from any thread on a node that spins in
III's `MultiThreadedExecutor`, rclcpp's `SingleThreadedExecutor` or
`MultiThreadedExecutor`, or an rclpy executor: from a behavior-tree thread
(the maneuver reference client's stop timer), an ingress thread, a
lifecycle transition on another executor thread, or the constructor of an
object built while the node spins. rclcpp adds the entity to its callback
group and then triggers the node's and the group's notify guard conditions.
Under rmw_fastrtps a guard-condition trigger stays set until a wait reports
it, so the executor rebuilds its wait set after the entity exists, whether it
was waiting, busy in callbacks or returning from a wait at that moment. The
rebuild drops destroyed entities before it adds new ones, so a new entity at
a destroyed one's address is added too. `iii_drone_core_executor_entity_wakeup_test`
covers each interleaving for these executors, with the ingress pattern
(a callback group spun by its own `SingleThreadedExecutor`), and so guards a
change in rclcpp or the RMW.

rclcpp's `EventsExecutor` (Jazzy, rclcpp 28.1.x) breaks that last part. Its
entity collection is keyed by the entities' rcl handle addresses and does not
drop destroyed entities first. A timer, subscription or service created after
another one was destroyed, at the address the destroyed one had, is taken for
the old entity and never serviced, with no log. Replacing a timer from another
thread reproduces it every time (N96). Only the flight recorder uses it:
rosbag2's recorder adds a subscription per new topic from its discovery thread
while it spins, and destroys none until it stops. Do not move a node that
replaces entities while it spins (the maneuver controller, the mission
executor, any node with a stop or retry timer) onto the `EventsExecutor`.
Core's `test/test_executor_rules.py` allows it only in the flight recorder.

III Python processes spin their nodes on one thread (`SingleThreadedExecutor`
or `rclpy.spin`) unless a callback must wait for another callback's result.
rclpy's `MultiThreadedExecutor` defaults to one thread per CPU (4 on the Pi 5,
14 in a workstation container), and in a test harness it held the process's
GIL for up to 2.8 s at a time. The system daemon, the Runtime API, the
configuration TUI client and the test harnesses use one thread: their service
and lifecycle calls wait on their own threads (daemon and HTTP threads), and the
executor only completes the responses. The configuration server is the
exception. Its public services and its graph reconciliation each block on
managed nodes' parameter responses, so it spins on exactly
`EXECUTOR_THREADS = 4` threads (`configuration_server_node.create_executor()`).
Measured in SIM on 2026-12-11 (N63, an inspection mission each):

- **Configuration server:** the 20 ms sleep after every callback is gone, and
  the callback lateness dropped from about 90 ms (p99) to about 3 ms.
- **System daemon:** about 20 fewer threads (25 instead of 45), at the same
  CPU (about 10 %).
- **Runtime API:** unchanged. Its remaining 0.1-0.2 s stalls come from other
  work, not from its executor.

`mission_executor` is gated by `micro_ros_agent: ready` and depends only on the control entities (section 2.6). The agent runs from boot and may be alive while PX4 is absent; readiness follows configured FMU topic heartbeats. This supports booting III before PX4 SITL or the physical flight controller is available, then bringing PX4 online later and running `iii system start`.

## 6. Runtime Topology Summary

Typical complete system topology (sim or real profile dependent):
1. CLI boot ensures the supervision daemon is alive.
2. Daemon launches the canonical system graph for the selected profile.
3. Daemon starts the boot-level entities (`micro_ros_agent`, `arming_authority` and, in `opti_track`, `opti_track_pose_relay`); the authority registers its PX4 arming check once PX4 is on the agent.
4. CLI creates a tmux session whose panes observe logs and status.
5. `iii system start` starts required services and activates lifecycle nodes whose dependencies are available.
6. TF and sensor ingress are brought to active state via managed nodes.
7. Perception chain stabilizes powerline state.
8. Control primitives become available via action servers.
9. Mission executor registers PX4 modes and drives behavior trees when PX4 readiness is present.
10. GUI v2 observes status and injects operator commands/parameter changes
    through `iii-runtime-api`; the legacy Tk `iii_gc` node remains available as
    reference tooling but is not the primary operator GUI.

## 7. Arming authority

III has one arming authority: the `arming_authority` boot-level entity
(III-Drone-Mission, `src/arming/`). It registers **one** generic PX4
external arming check (px4-ros2-interface-lib `HealthAndArmingChecks`,
registration `iii_arming_authority`, no mode: it gates arming in every mode)
and has PX4 deny arming, for RC, QGroundControl, the GUI and `iii` alike,
while any **hold** is active.

- **Holds.** An owner places, refreshes or releases a hold with
  `/arming_authority/hold` (`iii_drone_interfaces/srv/SetArmingHold`: `op`
  `OP_HOLD`/`OP_RELEASE`, `owner`, `reason`, `ttl_s`). Holds are keyed by
  owner. A hold lives for its ttl, cut to at most 30 s; its owner refreshes
  it by holding again before the ttl ends (the III owners hold for 10 s and
  refresh every 3 s). A hold not refreshed expires and is logged, so a dead
  owner never blocks arming for longer than its ttl.
- **Status.** `/arming_authority/status` (`ArmingAuthorityStatus`, reliable,
  transient local, about once a second, after every change and after every
  reply to PX4): `px4_registered`, `px4_detail`, `last_px4_request_age_s`,
  `px4_requests`, `arming_denied`, `max_ttl_s` and the holds (`owner`,
  `reason`, `age_s`, `ttl_s`, `expires_in_s`, `reported_to_px4`: PX4 asked
  after the hold was placed and was told to deny arming). `iii system status`
  shows it under "Arming authority"; the GUI's Arm button lists the other
  owners' holds among its disabled reasons.
- **PX4.** Each reply carries one failure event per hold (at most five; the
  fifth then says there are more), with the event id of
  `iii_arming_hold_<owner>` (characters other than `a-z0-9_` as `_`). PX4
  forwards the event id, not a text: QGroundControl shows "Arming denied:
  Resolve system health failures first" and an event's text only when the
  PX4 firmware carries that event in its metadata, which the pinned PX4 does
  not for III's ids. The reasons are in `iii system status`, the GUI and the
  authority's log.
- **PX4's own checks.** A refusal by PX4's own health and arming checks (not
  an III hold) is named by the Runtime API from PX4's `FailsafeFlags`
  ("PX4 arming checks have not passed: PX4 reports battery unhealthy ...")
  and logged once per change at WARNING by `iii_drone_runtime.px4_health`
  (`src/III-Drone-Runtime/README.md`).
- **PX4 or the agent absent.** The registration runs on its own thread and
  node: while nothing publishes PX4's arming check requests it waits; once
  PX4 is there it registers (retrying every 5 s when PX4 refuses). A PX4
  that is still starting does not answer the first attempts: those are
  logged at INFO, and only a registration still failing after 30 s is an
  ERROR (once per failure text; the next registration says after how many
  seconds of retries it got in). When PX4
  stops asking for 10 s (a PX4 reboot, a DDS agent restart) it drops the
  registration and registers again once PX4 is back. Holds are kept
  meanwhile; `reported_to_px4` starts over with the new registration.
- **Settings** (environment only, never III managed parameters):
  `III_ARMING_AUTHORITY_MAX_TTL_S` (default 30, 1 to 300),
  `III_ARMING_AUTHORITY_PX4_LOST_AFTER_S` (default 10, 4 to 60),
  `III_ARMING_AUTHORITY_REGISTRATION_NAME` (default `iii_arming_authority`,
  under 25 characters), `III_ARMING_AUTHORITY_PX4_TOPIC_PREFIX` (default
  empty: `/fmu/...`). An invalid value is logged and the default used.

Two kinds of hold:

- A **condition hold** is held while a condition lasts and has one owner per
  condition (`<prefix>/<name>`): set when the condition starts, released
  when it ends.
- An **operation hold** is held while one operation runs. Every operation
  gets an owner of its own (`<prefix>/<name>/<n>`), so two overlapping
  operations never release each other's hold, and the hold ends at the
  operation's own timeout even when the operation hangs: the client then
  releases it and logs a WARN. A hung operation never keeps the aircraft on
  the ground for longer than its timeout.

The owners and their holds:

| Owner | Reason (example) | While | Kind | Authority unreachable |
| --- | --- | --- | --- | --- |
| `system_daemon/px4_log_download` | PX4 log download running | a PX4 log downloads (`iii flight-data pull`) | condition; confirmed: no download starts before the status shows the hold reported to PX4 while registered | the download is refused |
| `system_daemon/px4_reboot` | flight controller reboot running | `iii px4 reboot` runs | condition | the reboot runs (PX4 cannot arm while it reboots) |
| `system_daemon/recording` | (why the recording is unhealthy) | the flight recording is unhealthy on `real` and `opti_track` (never during a mission or Custom Operation) | condition | WARN |
| `system_daemon/lifecycle/<n>` | III system stop running | a lifecycle command (boot, start, stop, restart, shutdown, service start/stop/restart, auto-boot) runs; ends at the command's timeout (300 s) | operation | the command runs (boot starts the authority; the others are recovery actions or are refused in flight anyway); its reply's `arming_hold` says so and the daemon logs a WARN |
| `configuration_server/<service>/<n>` | configuration snapshot load running | every ground-only configuration write: `load_parameters`, `sync_default_parameter_set`, `set_boot_parameter`, `activate_pending_boot_parameters`, an `apply_configuration_transaction` with a boot-only value; ends after 60 s. A live write (`set_parameter_from_gc`, a batch of runtime-editable values) holds nothing: it may run during a mission, whose own arm (Leave Cable) a hold would deny ([configuration-system.md](configuration-system.md) 5.1.1) | operation | the write waits up to 5 s, then is refused and changes nothing |
| `mission_executor/mission_selection/<n>` | mission selection being applied: field-hover | the mission executor applies and stores a mission selection (every entry point: CLI, GUI, Runtime API, MCP); refused when PX4 reports the vehicle armed or in the air ([mission selection](mission-and-behavior-layer.md#mission-selection)); C++ client `ArmingHoldClient`, ttl 10 s, refreshed every 3 s; ends after 60 s | operation | refused: the authority must answer within 1.5 s (waiting for its service that long), else nothing is selected |
| `runtime_api/clock_not_settled` | onboard clock is not settled: ... | chrony has not settled the clock (aircraft profiles) | gate (condition), once a second | WARN and `runtime_arming_holds` in `iii system status`; the Runtime keeps refusing its own arm |
| `runtime_api/custom_operation_selected` | Custom Operation is still selected from the last flight; select Hold (iii px4 hold) before arming | PX4's mode is Custom Operation, the aircraft is not armed and not on a cable (in flight Custom Operation is an ordinary mode: no hold, so PX4's arming checks stay passed); released at the next second once another mode is selected | gate (condition), once a second | as above |
| `runtime_api/px4_parameter_baseline/<n>` | PX4 parameter baseline being written | `iii px4 param-baseline` writes and reboots; ends after 300 s | operation | refused: nothing is written |
| `runtime_api/parameter_cold_restart/<n>` | parameter cold restart running | the GUI's "Apply pending constants": the cold restart of III and the activation after it; ends after 300 s | operation | refused: nothing is restarted |
| `runtime_api/opti_track_calibration/<n>` | OptiTrack body-alignment calibration running | from the accepted start until the result is persisted or the session fails or is cancelled; ends after 300 s | operation | the start is refused before the relay is asked |
| `runtime_api/cli/<name>/<n>` | iii deploy dev: source sync | a lease the CLI takes through `POST /cli/arming/hold`: `deploy_dev`, `deploy_missions`, `host_provision` from right after the vehicle gate until the restart of the daemon and the Runtime API ends it; `config_sync` around `iii config sync`'s file write; ends at its lease (at most 900 s) unless renewed | operation | the operation runs (III is down: nothing can hold, see below) and reports `arming hold: ... not held` as a warning |

A hold is never sent silently into the void. Each client (the daemon's,
the configuration server's, the Runtime API's, the mission executor's) logs a WARN when it has wanted
holds it cannot send because the authority does not answer, and again when
they go out; the daemon's `arming` status and the Runtime's
`runtime_arming_holds` (both in `iii system status`) carry `reachable` and
the reason. "Unreachable" means no fresh status from the authority (none, or
older than 3.5 s) or its hold service not available.

Holds are best effort at both ends, except the PX4 log download's: placing
one is not confirmed (PX4 asks every 3 s, so an arm in the first seconds of a
short operation can still pass), and a release is not awaited (PX4 may deny
arming for up to about 3 s after a release). The mission's arm on the cable
retries for about 8 s for that reason (`leave_cable_tree.xml`; a gripper-node
restart on the cable takes the lifecycle hold). The Runtime keeps refusing its
own (GUI, `iii`) arming for its gates with the same text, and its Arm button
lists every other active hold.

What holds nothing, by decision (arming audit D10): flight, mission and
Custom Operation commands; gripper commands, also with the GUI's operator
override; live tuning in PX4 Hold (it holds, but is never refused); perception
and overview commands; `iii viz`; auto-boot on/off; `iii flight-data clear`;
and the laptop-only commands.

Accepted gaps:

- **Nothing holds while III is down** (D5). A shutdown, a cold restart, a
  daemon restart, `iii deploy dev`, `iii deploy missions` and `iii host
  provision` stop the authority; from then until it is back, PX4 arms on its
  own checks. A pilot arming by RC while III is down is a pilot decision;
  nothing short of a PX4-side change could close the gap. The CLI's lease
  covers the part before the restart.
- **`iii api restart` drops the Runtime's gate holds** (D8) for the length of
  the restart (they lapse with their 10 s ttl and are placed again within a
  second of the Runtime API being back).

Lifecycle commands that would take III's PX4 modes, the DDS agent or the
authority from a flying aircraft are refused in flight by the system daemon
for every entry point alike, and the authority is not stopped while another
owner holds arming: see
[supervision-and-process-management.md](supervision-and-process-management.md),
"Refused in flight".

Safety properties:

- A hold only gates arming: PX4 applies a generic check's failure to its
  arming bits (`can_arm`), never to a running mode (`can_run`), so a hold
  appearing in flight changes nothing in flight; it never disarms or changes
  the mode.
- Nothing makes arming impossible for good: every hold expires after its ttl
  (at most 30 s) unless refreshed; when the authority dies, PX4 removes its
  silent generic check after about 12 s (PX4 drops an unresponsive generic
  check instead of flagging it), and with no registered external check PX4
  arms on its own checks alone; at `iii system shutdown` the authority
  withdraws its registration at once.
- The mission executor registers only its PX4 modes. Their per-mode arming
  and run conditions belong to the modes (PX4 requires the mode's own node
  to answer them) and are not holds.

## 8. Managed parameters

Only managed nodes may use III managed parameters (the node-side
`Configurator` of III-Drone-Configuration). The system specification lists,
per managed entity, the nodes it runs that use them (`parameter_nodes`):

| Entity | Parameter node |
| --- | --- |
| `charger_gripper` (`real`, `sim`) | `/payload/charger_gripper/charger_gripper` |
| `hough_transformer`, `pl_dir_computer`, `pl_mapper` | `/perception/<name>/<name>` |
| `trajectory_generator`, `maneuver_controller` | `/control/<name>/<name>` |
| `mission_executor` | `/mission/mission_executor/mission_executor` |
| `custom_operation` (wrapper) | `/custom_operation` |
| `tf` (wrapper) | `/drone_frame_broadcaster/drone_frame_broadcaster` |

The daemon passes the profile's list to the configuration server in
`III_CONFIGURATION_MANAGED_PARAMETER_NODES` (comma separated) on its command
line (a `managed_parameter_nodes` ROS parameter also works). The server reconciles and serves III managed
parameters only to those nodes; any other node that declares them is
refused, logged once as an error with the reason, published on
`/configuration/configuration_server/managed_node_refused` (transient local)
and gets no values. Without a list (tests, a server started by hand) it
serves every node, as before. Node names are compared normalized
(`/ns/node`). The configuration server's own client services (manifest,
apply, snapshots, used by the Runtime API) are not node-identified and stay
open to clients.

Always-on code never uses the Configurator: the system daemon and supervisor
(III-Drone-Supervision, `flight_data/` included), the Runtime API (a client
of the configuration server, which is allowed), the CLI and every boot-level
entity, the OptiTrack pose relay included (its sources in III-Drone-Core).
The configuration server is a boot-level entity too: it serves the
Configurator and never uses it, and its sources are scanned like the others'. Tests in each package's suite enforce it:
`test_managed_parameters.py` (Supervision: the package itself and every
boot-level entity found in the spec through its `sources`; a third-party
entity is `external`), `test_runtime_no_configurator.py` (Runtime),
`test_cli_no_configurator.py` (CLI) and `test_arming_authority_isolation.py`
(Mission).
