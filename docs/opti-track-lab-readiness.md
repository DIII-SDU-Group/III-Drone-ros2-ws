# OptiTrack Lab Readiness

This is the commissioning worksheet and acceptance boundary for the
`opti_track` runtime profile in the SDU OptiTrack lab. It records the lab facts,
describes how the aircraft consumes motion capture, and lists the one-time
commissioning steps. The per-session flight procedure is the
[OptiTrack lab session checklist](opti-track-lab-session-checklist.md). Nothing
here arms the aircraft or authorizes a flight on its own.

## Authority and safety boundary

- Target profile: `opti_track`, a reduced "flight basics" aircraft profile. The
  lab has no cable, so the canonical cable/inspection missions cannot run
  there; the profile has its own OptiTrack missions. It must work with and
  without the payload mounted.
- Every commissioning step below runs with the aircraft disarmed and no
  propulsion battery connected. Flights need a safety pilot on RC and follow the
  session checklist.
- III deployment and provisioning never arm the vehicle and never write PX4
  firmware or parameters. The PX4 baseline below is its own explicit command,
  `iii px4 param-baseline`, which refuses unless PX4 reports disarmed and
  landed.
- Provisioning and deployment restart the Pi's runtime services and are refused
  unless the aircraft is provably disarmed and landed and the session to the Pi
  runs over Ethernet, not the lab Wi-Fi
  ([vehicle gate](host-provisioning.md#vehicle-gate)).
- Lab rules: change nothing in Motive or on the lab gateway except your own
  rigid body. Motive must stay on, and be returned to, its default
  configuration. Only the lab maintainer calibrates the system.

## Lab reference document

The lab's setup document is kept locally at
`docs/references/OptiTrack_setup.pdf`. It is excluded from Git (listed in
`.git/info/exclude`) because it contains credentials. Never commit it and never
copy a password, Wi-Fi passphrase, or login from it into the repository; take
them from the document or the lab maintainer when needed.

## Lab facts settled by the lab document

| Fact | Value |
| --- | --- |
| Motion-capture software | Motive 3.1.4 on the lab Windows PC, fixed address `192.168.10.3` |
| Stream | NatNet unicast from `192.168.10.3` to the lab gateway `192.168.10.1` (command UDP 1510, data UDP 1511), about 120 Hz |
| Lab gateway | Raspberry Pi at `192.168.10.1`: router, DHCP (pool `.10`–`.254`, 60 min leases), NAT, and internet for `192.168.10.0/24` |
| ROS topics on the gateway | `/rigid_bodies` (`mocap4r2_msgs/msg/RigidBodies`, about 120 Hz) and `/body_splitter/body_<id>/pose` (`geometry_msgs/msg/PoseStamped`, one topic per rigid body, header copied from `/rigid_bodies`) |
| Pose topic QoS | best effort, volatile, keep last 1 |
| ROS domain | 0 (no explicit `ROS_DOMAIN_ID`); no ROS security, trusted private network |
| Rigid-body naming | Motive rigid-body name = its numeric Motive ID (lab convention), so ID `<id>` publishes on `/body_splitter/body_<id>/pose` |
| Wi-Fi | Asus access point (AP mode, no DHCP), SSIDs `OptiTrack` (2.4 GHz) and `OptiTrack_5G` (5 GHz). Use `OptiTrack_5G`: the 2.4 GHz network collapsed under 120 Hz multicast |
| Stream watchdog | The gateway checks `/rigid_bodies` once a minute and restarts its mocap service after 8 s without data; recovery takes about 25 s, so outages of up to about 1.5 min are possible |

## Still to capture at the lab

Record observed values, not defaults. Keep the evidence (screenshot, command
output, or log name).

| Required fact | Observed value | Evidence retained |
| --- | --- | --- |
| Aircraft rigid-body ID (`III_OPTI_TRACK_RIGID_BODY_ID` in the Pi's `/etc/iii/opti_track.env`, set with `iii host provision --opti-track-rigid-body-id`) | 10 | 2026-10-09 |
| Motive up axis and world axes/origin as published on `/body_splitter/body_<id>/pose` | Z-up (a level aircraft reads 1.1° tilt); +x and +y checked by hand against PX4 local position | 2026-10-09, hand axis check 2026-10-29 |
| Rigid-body axes relative to the aircraft body (created with the nose along Motive +x) | Nose about 90° CCW from rigid-body x; corrected by the body alignment | push test 2026-10-29; flight log 12 (heading error −90°) |
| Body-alignment calibration result (roll, pitch, yaw; residual, uncertainty, delay) | roll 1.1°, pitch −0.2°, yaw 88.47°; residual 1.4°, uncertainty 0.26°, delay about 10 ms | 2026-10-29, Pi snapshot `runtime_parameters_20261029_114421_391942.yaml`; recalibrated 2026-12-07 into the Pi's `opti_track` living set, to be imported into the calibration file (commissioning step 5) |
| Clock of the pose header stamps (Motive frame time or gateway receive time) |  |  |
| Pose rate on the drone Pi over `OptiTrack_5G`, and Wi-Fi round-trip time to `192.168.10.1` | 120 Hz into the relay, 50 Hz out, 0 rejected; round-trip time not measured | 2026-10-09 |
| Cage dimensions (distance from the takeoff point to the nearest net, ceiling height), for choosing mission waypoints | 3.4 m (x) × 3.9 m (y) × 2.6 m; distance to the nearest net not measured | 2026-10-09 |
| `MPC_THR_HOVER` per payload configuration (with and without the payload) | 0.80 in both baselines (2026-12-03), from 0.79–0.88 measured 2026-12-01 to 12-03; 0.70 on 2026-11-02 before the airframe changed | flight logs 2026-11-02 and 2026-12-01 to 12-03, `hover_thrust_estimate` |
| Tuned `EKF2_EV_DELAY` from the first flight logs | 15 ms (vision yaw rate lags the gyro by about 10 ms) | flight log 2026-11-02 |

Stop if a value is unavailable, ambiguous, or inconsistent with the Motive
display. Do not select a rigid body by a guessed ID and do not infer the axis
convention from a diagram alone: verify it with the disarmed acceptance in the
session checklist.

## How the aircraft uses motion capture

```text
Motive (192.168.10.3) --NatNet unicast--> lab gateway (192.168.10.1, ROS domain 0)
   /body_splitter/body_<id>/pose
        |  lab Wi-Fi OptiTrack_5G (drone Pi wlan0, DHCP, owns the default route)
        v
drone Pi: opti_track_pose_relay   (lab side: domain 0, subscription only)
        |  /fmu/in/vehicle_visual_odometry (stack domain 42, PX4 NED/FRD)
        v
micro_ros_agent UDP 8888 --Ethernet 10.41.10.1 <-> 10.41.10.2--> PX4 EKF2
QGroundControl <--telemetry radio--> PX4
```

- **Network.** The drone Pi joins `OptiTrack_5G` as a provisioned Wi-Fi client.
  The PX4 Ethernet link (`10.41.10.1/24`) and the workstation USB-Ethernet link
  (`10.42.0.15/24`) are unchanged; Wi-Fi owns the default route while it is
  associated. The ground computer joins the same Wi-Fi to reach the Pi.
  QGroundControl uses the telemetry radio, not the Pi.
- **Two ROS domains.** Only the relay's motion-capture subscription joins the
  lab domain 0. Everything else, including PX4 through the agent, runs in the
  stack domain provisioned as `iii_ros_domain_id` (default 42). PX4's
  `UXRCE_DDS_DOM_ID` must equal it. The stack domain must not be 0 for
  `opti_track`; `iii host provision` refuses that.
- **Pose relay** (`opti_track_pose_relay` in III-Drone-Core), a boot-level
  entity of the `opti_track` runtime, like the DDS agent it needs: the system
  daemon starts it at `iii system boot`, watches it and restarts it with a
  bounded backoff when it exits, and `iii system start`, `stop` and `restart`
  leave it alone (unless named in `--select-nodes`), so stopping the stack
  never cuts PX4's position source. It forwards the latest pose of the
  configured rigid body to `/fmu/in/vehicle_visual_odometry` at 50 Hz while the
  pose is fresher than 0.15 s, with the timestamp left for PX4 to stamp on
  arrival (`UXRCE_DDS_SYNCT 0`; `EKF2_EV_DELAY` models the latency), but only
  with a valid body-alignment calibration (below). When poses stop, it stops
  publishing. Its readiness heartbeat `/opti_track/pose_relay/fresh` (2 Hz) is
  published only while it forwards fresh poses; supervision gates the mission
  nodes on it, so `iii system start` waits up to 120 s for motion capture and
  a calibration. Its health (`/opti_track/pose_relay/health`, 2 Hz) says
  `forwarding: ...` or `not calibrated: <reason>; pose stream: ...`;
  `iii system status` shows it beside the relay, and the GUI's external-vision
  block and calibration panel show it too.
- **Relay settings are host settings**, not managed parameters: the relay uses
  no Configurator and reads `III_OPTI_TRACK_*` from the environment the system
  daemon passes on. On the aircraft they are in `/etc/iii/opti_track.env`,
  which both the system daemon and the Runtime API units read. `iii host
  provision --profile opti_track --opti-track-rigid-body-id <id>` writes the
  rigid-body ID there once; later runs keep it, and an `opti_track` run is
  refused while the Pi has none. The others keep their defaults unless added
  to the file by hand: `III_OPTI_TRACK_LAB_ROS_DOMAIN_ID` (0),
  `_OUTPUT_RATE_HZ` (50), `_STALE_TIMEOUT_S` (0.15), `_POSITION_VARIANCE_M2`
  (0.0001), `_ORIENTATION_VARIANCE_RAD2` (0.0004), `_SEND_ORIGIN` (true),
  `_ORIGIN_LATITUDE_DEG` and `_ORIGIN_LONGITUDE_DEG` (55.3672, 10.4310), and
  `_CALIBRATION_FILE` (below). They are read when the relay starts; after
  editing the file, restart the system daemon. Without a rigid-body ID, or with
  an invalid value, the relay stays alive but idle and its health names the
  variable. The origin altitude is always 0 m: PX4 fuses vision height as an
  absolute altitude, so any other origin altitude would offset every PX4
  height (an earlier 20 m origin put PX4's local z 20 m below the lab's).
- **Body-alignment calibration** (opti_track profile only). The relay rotates
  each orientation by the fixed rotation between the rigid body and the
  flight controller. That rotation is host state of the aircraft in its own
  file, `$CONFIG_BASE_DIR/opti_track/calibration.yaml`
  (`/home/iii/.config/iii_drone/opti_track/calibration.yaml` on the Pi;
  `III_OPTI_TRACK_CALIBRATION_FILE` overrides it, as the rehearsals do): the
  rigid-body ID, roll, pitch and yaw (Z-Y-X degrees), and when and how it was
  made (time, source, session, residual, uncertainty, measured OptiTrack
  delay). The relay measures the rotation itself: started from the GUI Flight
  page or `iii opti-track calibrate`, it compares the OptiTrack orientation
  with the flight controller's gyro (`/fmu/out/vehicle_angular_velocity`)
  while the operator moves the disarmed aircraft by hand, estimates the
  OptiTrack delay, and ends with a tone once it has collected at least 720° of
  rotation about several axes with a residual within 6° and an uncertainty
  within 0.5°. It needs no forwarding for that, so it runs on an uncalibrated
  aircraft. The Runtime API then writes the file atomically (a temporary file,
  fsync, rename; the previous valid file kept as `calibration.yaml.bak`) and
  has the relay reload it (`/opti_track/pose_relay/calibration/reload`): the
  relay forwards with it at once, bumping the odometry reset counter so PX4
  resets its heading. The relay refuses to start a calibration while armed or
  without a pose, aborts it when the vehicle arms or the pose is lost for 2 s,
  and refuses a reload while armed. Its status is on
  `/opti_track/pose_relay/calibration` (latched).
- **The forwarding rule.** The relay forwards no pose to PX4 unless the
  calibration file holds a valid calibration of its configured rigid body. It
  reads the file only when it starts and on a reload, never during a flight.
  Not calibrated, with the reason in its health and status, are: no file (a
  removed file withdraws the calibration), a file that cannot be read or is
  invalid, and a calibration of another rigid body. Only an unreadable or
  invalid file falls back to `calibration.yaml.bak`, when that is a valid
  calibration of the same rigid body (the health says so).
- **EKF origin.** With `send_origin`, the relay sets PX4's EKF global origin
  (at 0 m) once per flight-controller boot, and again while disarmed if PX4
  reports an origin at another altitude, so PX4 has the global position that
  Hold, takeoff, and landing need without GPS. Sending it needs no
  calibration: the origin is a fixed latitude and longitude that does not
  depend on the body alignment, and the relay sends it only while EKF2 intends
  to fuse vision position (`cs_ev_pos`), which an uncalibrated relay, sending
  no vision, never makes happen.
- **PX4 clock.** There is no GPS in the lab, so PX4 restores the time saved at
  its last power-off and falls behind; the Runtime API sets PX4's clock from
  the Pi while disarmed (see
  [PX4 clock without GPS](ground-control-and-operator-tools.md#px4-clock-without-gps)).
  Log dates are therefore right from about 5 s after the Runtime API connects.
- **Estimator.** EKF2 fuses vision horizontal position, vertical position, and
  yaw; vision is the height reference and the barometer is the backup. There is
  no GPS and no magnetometer. Without vision the EKF dead-reckons for at most
  1 s (`EKF2_NOAID_TOUT`) before PX4's position failsafes act.
- **Reduced graph.** Supervision runs `tf`, `trajectory_generator`,
  `maneuver_controller`, `mission_executor`, `custom_operation`, the
  boot-level `configuration_server`, `micro_ros_agent` and `arming_authority`,
  and the pose relay, boot-level as well. There is no
  payload, perception, overview provider, cable camera, or mmWave node; see
  [the node graph](runtime-launch-and-node-graph.md). The system daemon
  records one rosbag per flight; see [Flight data](flight-data.md).
- **Missions** (installed `iii_drone_mission` catalog, profile `opti_track`).
  All geometry is in lab (Motive) coordinates, with the origin at the cage
  centre on the floor, and is sized for the 3.4 m (x) by 3.9 m (y) by 2.6 m
  cage: the long legs run along y.
  - M1 `opti-track-hover`, "OT Hover" (profile default): takes over from a
    pilot hover, holds 10 s, flies to the cage centre at 1.2 m, holds, climbs
    to 1.5 m, holds, returns to 1.2 m, holds, then hands over to PX4 Hold.
  - M2 `opti-track-maneuvers`, "OT Maneuvers": airborne start; a box
    (half-size 0.5 m at 1.2 m) flown stop-and-go and blended, yaw in place
    ±90° and 180°, a height step to 1.5 m, a waypoint path at the real set's
    interpolation limits, capped in `opti_track` at 1.35 m/s and 0.9 m/s
    vertically (no tree override since 2026-12-09), then Hold.
  - M3 `opti-track-cycle`: "OT Takeoff" (may arm when started on the ground;
    takes off to 1.2 m; waits up to 60 s for the operator's Proceed intent from
    the GUI and lands if none arrives), then "OT Shuttle" (±0.6 m along y with a
    180° turn), then "OT Land" (PX4 land, disarm on touchdown).
  - M4 `opti-track-mode-loop`: "OT Loop Takeoff", then an endless mode loop
    "OT Lower Stop-and-Go" (0.8 m (x) × 1.2 m (y) rectangle at 1.2 m, stopping at each
    corner), "OT Upper Stop-and-Go" (the same at 1.6 m), "OT Lower Blended",
    "OT Upper Blended", and back to the lower stop-and-go. The pilot (stick or
    RC mode switch) or the GUI ends it. It exercises many mode transitions.

The relay (III-Drone-Core), the reduced supervision graph with the relay as a
boot-level entity (III-Drone-Supervision), the bootable `opti_track` profile
(III-Drone-Configuration), the OptiTrack missions (III-Drone-Mission), the
calibration file and the GUI's external-vision state (III-Drone-Runtime,
-Contracts, -GC) come from those packages. Confirm that the deployed revision
contains them before the lab session: `iii system status` on an `opti_track`
boot lists `opti_track_pose_relay` under the boot entities, with its health.

## One-time commissioning

All steps run with the aircraft disarmed and no propulsion battery. The
workstation reaches the Pi over the USB-Ethernet link (`10.42.0.15`), so a Wi-Fi
change cannot cut the provisioning session.

Keep this order. While the Pi is on `opti_track` and the flight controller
still carries another profile's transport, the Pi cannot read the vehicle
state, so a deployment in between is refused unless forced.

### 1. Deploy

```bash
iii deploy dev --host 10.42.0.15 --build
```

The deployed revision must contain the package changes listed above. Every
deployment restarts the system daemon and the Runtime API.

### 2. Provision the Pi for `opti_track` with the lab Wi-Fi

Prerequisites: an editable Pi as in [host provisioning](host-provisioning.md),
and the lab Wi-Fi passphrase in an owner-only file outside the checkout (for
example `~/.config/iii/optitrack-wifi.psk`, `chmod 600`, passphrase on the first
line). Preview first; the preview never reads or prints the secret:

```bash
iii host provision --host 10.42.0.15 --profile opti_track \
  --wifi-ssid OptiTrack_5G --wifi-psk-file ~/.config/iii/optitrack-wifi.psk \
  --wifi-country DK --wifi-hidden --dry-run
```

The lab network does not broadcast its SSID, so `--wifi-hidden` is required:
without it the Pi never finds the network.

Add `--opti-track-rigid-body-id 10` (the aircraft's Motive rigid-body ID) the
first time; later runs keep the stored ID, and a run is refused while the Pi
has none. Then run the same command without `--dry-run`. It writes
`/etc/iii/runtime.env` with `III_SYSTEM_PROFILE=opti_track` and
`ROS_DOMAIN_ID=42`, stores the rigid-body ID in `/etc/iii/opti_track.env`,
installs the Fast
DDS service overrides for that domain, stores the Wi-Fi client as the
`opti_track` slot (`/etc/iii/wifi/opti_track.yaml`, root-only), activates it as
`/etc/netplan/85-iii-wifi.yaml`, and restarts the system daemon and the Runtime
API. Without `--wifi-psk-file` the command prompts for the passphrase.

`opti_track` requires a Wi-Fi client and the rigid-body ID. The Wi-Fi and
rigid-body options are needed only the first time: later `iii host provision --profile opti_track` runs activate the
stored client again, also after the Pi was provisioned for `hil` or `real` in
between.

Evidence (the Wi-Fi associates only within range of the lab network; it never
delays boot elsewhere): `iii host inspect --host 10.42.0.15` lists `wlan0` with
a `192.168.10.x` address. On the Pi, `ip route show default` names `wlan0` (via
`192.168.10.1`) and `grep ROS_DOMAIN_ID /etc/iii/runtime.env` prints the
provisioned domain.

The Pi takes its time from NTP over the lab network's internet. As a fallback
for an unsettled onboard clock, `iii host clock sync` can make the ground
computer the Pi's time source; that needs chrony on the ground computer with
`allow 192.168.10.0/24` (see
[aircraft clock synchronization](ground-computer-installation.md#aircraft-clock-synchronization)).

### 3. Apply the PX4 OptiTrack baseline

Connect the flight controller's USB port to the ground computer and run, from
the workspace:

```bash
iii px4 param-baseline --profile opti_track --host 10.42.0.15 --dry-run
iii px4 param-baseline --profile opti_track --host 10.42.0.15
```

The first command only shows what differs. The second shows it again, asks for
confirmation, writes the differing parameters, reboots the flight controller
and verifies them. The first time it goes over USB, because the flight
controller does not yet talk MAVLink to the Pi on the `opti_track` port; later
runs go through the Pi. See [PX4 parameter baselines](px4-parameter-baselines.md).

The baseline is [`deployment/px4/parameters/opti_track.params`](../deployment/px4/parameters/opti_track.params).
It sets the uXRCE-DDS client to Ethernet (agent `10.41.10.1`, UDP 8888, the
Pi's stack domain, no time sync), MAVLink instance 2 to Ethernet UDP 14540,
vision-only EKF2 with the barometer as backup, and the lab failsafes (RC loss:
Land; position loss in Position mode: Altitude; low battery: Land; 6S battery;
takeoff altitude 1.2 m). It caps PX4 at 1.5 m/s horizontally, 1.0 m/s
vertically and 25 degrees of tilt (20 on the pilot's sticks in Altitude mode),
and holds the airframe, motor outputs, RC mapping, arming and the
telemetry radio's port as the `real` baseline does. No geofence is set in the lab: a breach would make PX4 take control
from the stack's mode, and the safety pilot is the backstop. It holds the lab
configuration's measured `MPC_THR_HOVER` (0.80, from the 2026-12-01 to
2026-12-03 flights) and `EKF2_EV_DELAY` (15 ms, from the 2026-11-02 flight); re-measure them after a payload change. QGroundControl can also load the file by hand (Parameters,
Tools, Load from file), followed by a reboot of the flight controller.

From now on the Pi compares the flight controller with this baseline before
every system boot and start, and refuses with the differing parameters when it
does not match.

The HIL baseline uses UDP 8889 and 14542 on the same flight controller. Before
HIL work, provision the Pi for `hil` and run `iii px4 param-baseline --profile
hil`: the HIL physical-PX4 disarm monitor listens on 14542.

### 4. Inspect the link

```bash
iii px4 inspect --host 10.42.0.15
```

Success requires the Pi address `10.41.10.1/24`, the PX4 peer, listeners on
UDP 8888 and 14540, PX4-originated UDP traffic, and one
`/fmu/out/vehicle_status_v1` sample in the provisioned ROS domain. A missing
sample with healthy UDP traffic means `UXRCE_DDS_DOM_ID` differs from
`ROS_DOMAIN_ID`, or the `opti_track` runtime (and its agent) is not running.

### 5. Calibrate, or import the earlier calibration once

The relay forwards nothing to PX4 until the aircraft has a calibration file.
An aircraft calibrated before the file existed (the Pi's `opti_track` living
parameter set held the alignment; it was calibrated there on 2026-12-07) needs
no recalibration: import it once, disarmed. The Runtime API must read the
vehicle state, so this comes after the PX4 baseline, with the `opti_track`
runtime booted (the relay reports its calibration file).

```bash
iii opti-track import-calibration --host 10.42.0.15
```

The Runtime API reads the retired `/opti_track/pose_relay/body_alignment_*`
values of the active `opti_track` set (or, once the new configuration
contract has retired them, from the set's reconciliation shadow under
`~/.config/iii_drone/iii_drone/shadows/opti_track/`), writes the calibration
file with `source: legacy-import` and where it came from, and has the relay
reload it. It is refused, and writes nothing, when a calibration file already
exists (so it never runs twice, and never replaces a calibration), when the
legacy alignment is zero (the aircraft was never calibrated: calibrate), or
when it belongs to another rigid body. It never runs by itself. Without a
legacy calibration, calibrate at the lab (session checklist, 3a). Check the
result with `iii opti-track calibrate --status --host 10.42.0.15`.

### 6. Accept at the lab

Follow the [session checklist](opti-track-lab-session-checklist.md): rigid
body, relay readiness, the body-alignment calibration, then the disarmed
acceptance that PX4's local position and heading follow Motive. Record the captured facts above.

## Recovery and stop conditions

- Stop if the rigid body's ID, the axis convention, the calibration or the
  relay's readiness is uncertain, or if PX4's local position disagrees with
  Motive. To withdraw a calibration, remove the calibration file (disarmed)
  and restart the relay (`iii system service restart opti_track_pose_relay`):
  it then forwards nothing until a new calibration. Keep the aircraft
  disarmed and keep the relay output and PX4 logs.
- If the pose stream stops, the relay stops publishing, PX4 loses vision after
  at most 1 s, and its failsafes act; the pilot takes over. Never restart
  services on the lab gateway; its watchdog recovers the stream.
- To return to HIL: `iii host provision --host 10.42.0.15 --profile hil`, then
  `iii px4 param-baseline --profile hil`. The `opti_track` Wi-Fi client stays
  stored for the next lab session; `--remove-wifi` on the `hil` profile removes
  the active client. Do not reset all PX4 parameters.
