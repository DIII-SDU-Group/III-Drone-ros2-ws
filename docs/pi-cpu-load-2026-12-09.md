# Pi CPU load, 2026-12-09

The `real` profile on the Pi 5 showed load 4.4-5.8 on 4 cores, a `ros2`
process at about 45 % of a core, 76-80 °C and `vcgencmd get_throttled=0xe0000`
(read-only inspection, stack running, older deployment). The Pi was offline
for this work, so it is built from the code, the configuration and the 12-08
recordings in `flight-data/real/2026-12-08/`, plus replays of a 12-08 bag on
the field laptop's devcontainer. Rising or saturated Pi CPU load counts as a
defect: this note finds the processes and causes, fixes what is safe and
data-neutral, and lists what the morning measurement must settle.

## 1. The recorder's cost model

### What the bags carry

All 12-08 recordings that ran with the stack up carry 134-139 topics at
**970-1,460 messages/s**, 1,250-1,450 in flight, and **73-122 KiB/s on disk**.
PX4's `/fmu/out` topics are 70-85 % of the messages. Flight 14-36-17Z (577 s,
one powerline-approach mission, 836,957 messages, 67 MB) decoded per topic,
streaming one chunk at a time:

| Group | Topics | Messages/s | Payload KiB/s |
|---|---|---|---|
| PX4 at about 100 Hz: `vehicle_local_position` (21.1), `estimator_status` (13.4), `vehicle_odometry` (11.5), `vehicle_global_position` (7.3), `vehicle_local_position_setpoint` (6.5), `vehicle_imu` (6.2), `vehicle_attitude` (5.5), `sensor_combined` (5.1), `vehicle_angular_velocity` (4.3), `vehicle_acceleration` (3.1) | 10 | 989 | 84.0 |
| Perception: `pl_mapper/powerline` (40 Hz, 27.1), `points_est` (40 Hz, 7.2), `transformed_points` and `projected_points` (30 Hz, 4.9 each), `pl_dir_computer` pose and quaternion (40 Hz, 5.6) | 6 | 220 | 49.6 |
| mmWave `points` (30 Hz, 5.9) and `points_full` (30 Hz, 10.6) | 2 | 60 | 16.5 |
| `/tf` | 1 | 50 | 4.9 |
| Everything else (PX4 at 1-17 Hz, control, mission, payload, status, `/rosout`) | about 115 | 131 | 19 |
| **Total** | **134** | **1,450** | **174** |

On disk: 55 MB of zstd chunks (2.3:1) plus 12 MB of MCAP message index, about
117 KiB/s. A message is 80 bytes on average. The recorder's work is
therefore per message, not per byte.

### What drives the recorder's CPU

`ros2 bag record` as the daemon ran it on 12-08: MCAP, `--storage-preset-profile
zstd_fast` (zstd chunk compression at the fastest level, no chunk CRC, 768 KiB
chunks), the default 100 MiB double-buffered cache, discovery every 100 ms,
`--all-topics --include-hidden-topics` minus image types, a best-effort QoS
override for the six `/fmu/in` topics, and `rosbag2_py`'s
`SingleThreadedExecutor`. Messages arrive serialized (no deserialization) in
`GenericSubscription`s.

Measured by replaying 95 s of 14-36-17Z (from 150 s, 1,410 messages/s, every
topic with its recorded QoS) into each setting on the field laptop's
devcontainer (x86, Fast DDS with shared memory as on the Pi; other agents'
builds ran meanwhile, so single runs vary by about ±3). Recorder CPU is
utime+stime of the recorder process over 60 s:

| Recorder setting | CPU, % of one core | Messages recorded |
|---|---|---|
| `ros2 bag record`, `zstd_fast`, discovery 100 ms (12-08) | 33.7, 33.8, 29.5 | 134,000-134,300 |
| the same, discovery 0.5 s or 1 s | 30.5, 29.7, 25.4 | 134,000-134,300 |
| `fastwrite` (no chunks, no compression, no CRC) | 32.4 | 134,250 |
| `none` (chunks with CRC, no compression) | 38.8 | 134,000 |
| `rosbag2_transport::Recorder` component, single-threaded container | 36.1, 33.3 | 134,300-137,900 |
| the component in `component_container_events_cbg` | 10.2, 10.6 | crashed at stop, no metadata |
| **`flight_recorder` (new): the same recorder on the events executor** | **10.5, 9.5, 7.9** | **134,580-134,800** |

What that says, setting by setting:

- **Compression: about 0 %.** zstd at its fastest level on about 220 KiB/s
  of chunk data costs well under 1 % of a core. `fastwrite` saves nothing
  measurable and doubles the bag (21 MB against 11 MB for the window).
  `none` costs more than `zstd_fast` because of its chunk CRCs. **Kept:
  `zstd_fast`.** No offline compression is needed.
- **Write cache: 0 %.** The cache consumer wakes per message whatever the
  cache size; a larger cache only holds more in memory (and loses more at a
  power cut). **Kept: the default.**
- **Discovery polling: about 4 points with `ros2 bag record`, nothing
  measurable on the events executor.** Every poll lists the graph and checks
  the publishers of every subscribed topic. A slower poll would delay topics
  that appear late: `/mission/behavior_tree/powerline_waypoints` sends one
  volatile message per mission, 2.3-3.2 s after its publisher appears.
  **Kept: 100 ms**, now explicit (`flight_recorder`'s node parameter would
  default to 1 ms).
- **QoS overrides and serialization: no cost.** The overrides only touch the
  six `/fmu/in` topics, and no message is deserialized.
- **The executor: about 70 % of the recorder's CPU.** The single-threaded
  executor waits on all ~135 subscriptions for every message
  (`rmw_wait` attaches and detaches each one). That is about 230 µs per
  message on the laptop. The events executor takes each message as its own
  event, at about 65 µs per message, and records the same messages.

### Duplicate recordings

`/sensor/mmwave/points` is a strict subset of `/sensor/mmwave/points_full`:

- **Code.** `iwr_publisher_node._publish_frame` publishes the x, y and z
  columns of the same array, with the same stamp and frame.
- **Data.** In 14-36-17Z all 17,243 stamp pairs (125,375 points) match byte
  for byte. One extra `points` message at the bag's start comes from
  subscription timing. The replay recorded by `flight_recorder` matches as
  well (2,781 pairs).

It is still **kept**. It is 2 % of the messages and 3 % of the payload, and
it is the topic that `pl_mapper` consumes and that `iii viz play` shows.
Dropping it would make every replay derive it first.

The bag's 100 Hz PX4 topics are not redundant with the ULog. PX4 logs only
while armed (the 14-36-17Z ULog has `sensor_combined` at an average of
17 Hz over the record), and the bag holds the companion-side receive times.
They are **kept**.

## 2. Other consumers, ranked

Without per-process Pi numbers this ranking is from message rates and code.
The morning measurement (section 4) settles it.

1. **The recorder (about 45 % observed).** It is about 70 % executor, about
   10 % discovery and under 5 % storage. **Fixed** (section 3): expected
   about 13 %.
2. **The Micro XRCE-DDS agent.** It bridges about 1,030 messages/s of
   `/fmu/out` (ten topics at 100 Hz) from PX4's UDP link into Fast DDS, and
   then delivers each one to every matched reader. On `real`, five of the
   ten 100 Hz topics have the recorder as their **only** reader:
   `sensor_combined`, `vehicle_imu`, `vehicle_attitude`,
   `vehicle_acceleration` and `vehicle_angular_velocity` (the last one also
   has the OptiTrack relay, on `opti_track` only). PX4's `dds_topics.yaml`
   decides what is bridged, and changing it is a PX4 change (not allowed).
   Leaving the topics out of the bag reduces the data (not allowed, and
   against the 2026-11-24 "every topic" decision). It also would not stop
   PX4 from sending them or the agent from receiving them. **Nothing
   changed; measure it.**
3. **Perception, by design.**
   - `hough_transformer`: OpenCV on 640×480 frames at 10 Hz.
   - `usb_cam`: YUYV to RGB at 10 Hz.
   - The mmWave driver: Python and numpy at 30 Hz.
   - `pl_mapper` and `pl_dir_computer`: 30-40 Hz.
   - The cable-camera wrapper's topic monitor already takes raw messages
     (no Python image deserialization since 2026-10-06), but Fast DDS still
     copies about 9 MB/s of images into it.

   **Nothing changed** (function, not waste). **Measure it.**
4. **The 100 Hz odometry and position readers.**
   - `/fmu/out/vehicle_odometry` has six C++ readers: the maneuver
     controller (awareness), `drone_frame_broadcaster`, the mission executor,
     the tree executor, the pylon overview provider and the custom
     operation.
   - `vehicle_local_position` has the awareness, both overview providers,
     the GNSS persistence, the Runtime API and the daemon's pre-arm gate.
   - Each C++ callback stores the newest message. The Python readers (the
     Runtime API and the daemon) already sample, so DDS receives the
     messages but Python does not see every one.
   - The real cost here is the per-sample work in
     `CombinedDroneAwarenessHandler::updateDroneLocation()`: 1-2 TF lookups
     and 3-4 string parameter lookups at 100 Hz (logging audit section 5).
     It is in Core and goes to the logging work (N39) together with M14.
5. **Executors.** Every C++ node already runs III's `MultiThreadedExecutor`,
   which does not rebuild its wait set after every callback. Each node's
   threads still wake per message. The events executor would help the
   busiest of them too: the maneuver controller and the mission executor
   each take about 300 PX4 messages/s. That is an architecture change, so it
   is **reported, not done**. Both replace timers while they spin, which
   rclcpp 28.1.x's events executor can silently never service
   ([runtime launch](runtime-launch-and-node-graph.md) section 5; N96).
6. **Logging: negligible** in normal flight (under 0.05 % of a core;
   logging audit section 5). The risk is a fault storm (C1 at 200 lines/s),
   which N39 throttles.

The load average also counts tasks in uninterruptible I/O, such as the bag
fsync every 5 s, journal copies and log appends on the SD card. Load 4.4-5.8
therefore does not by itself mean four busy cores. The measurement must
separate CPU from I/O wait.

## 3. Fixes

| Change | Where | Expected effect on the Pi |
|---|---|---|
| `flight_recorder`: `rosbag2_transport::Recorder` on rclcpp's events executor, configured by a parameter file. SIGINT and SIGTERM stop the recorder before ROS shuts down, so `metadata.yaml` is written. | Core `src/utils/flight_recorder/` | The recorder drops from about 45 % to about 13 % of a core (factor 0.29 measured). That is about 0.3 of a core less, and less heat. |
| The daemon runs `flight_recorder` when it is installed, with the same settings as before: storage, preset, hourly split, selection, hidden topics, QoS overrides, discovery 100 ms. The parameters are kept in `logs/ros2_bag/recorder_parameters.yaml`. `ros2 bag record` remains the fallback (`III_FLIGHT_RECORDER=ros2`). The status names the recorder (`recording.recorder`). | Supervision `flight_data/recorder.py`, `controller.py` | No data change: same topics (135 of 135 subscribed), same or more messages, same MCAP/zstd bag, same `Subscribed to topic` lines for the pre-arm gate. |
| The QoS override file carries full profiles (deadline, lifespan, liveliness, lease, namespace flag). rosbag2's parameter path refuses partial ones; `ros2 bag record` reads both. | Supervision | None. |
| Documentation: [flight data](flight-data.md) "Recording" and "Recorder cost". | workspace | None. |

What was verified:

- The replay benchmark above.
- The flight-record integration test (a real flight opened, recorded, cut
  with the 1 s overlap, closed and checked with
  `iii_drone_contracts.flight_record.verify_flight`) passes with both
  `flight_recorder` and `ros2 bag record`.
- The new and changed recorder unit tests pass.
- Core builds with `flight_recorder`.

The Pi gets the fix with the next `iii deploy dev --build`, which
cross-builds Core.

## 4. Morning measurement

The new 1 Hz `resources.jsonl` (N36) records per-process CPU (`procs.<name>.cpu`,
% of one core), the recorder under `ros2_bag`, the temperature and the
throttling bits.

1. **On the workstation: one SIM or HIL run of a mission (never on the
   field laptop).** For HIL, use the Pi on the bench with the `hil` profile,
   which has no propulsion battery. Then summarize the record:

   ```bash
   python3 - <<'EOF' flight-data/<profile>/<date>/<flight>/resources.jsonl
   import json, sys, statistics as st
   rows = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
   procs = {}
   for r in rows:
       for name, p in (r.get("procs") or {}).items():
           if p.get("cpu") is not None:
               procs.setdefault(name, []).append(p["cpu"])
   for name, v in sorted(procs.items(), key=lambda kv: -st.mean(kv[1])):
       v = sorted(v)
       print(f"{name:28s} mean {st.mean(v):5.1f}  p95 {v[int(0.95*(len(v)-1))]:5.1f}  max {v[-1]:5.1f}")
   tot = [r["cpu"]["total"] for r in rows if (r.get("cpu") or {}).get("total") is not None]
   temps = [r["temp_c"] for r in rows if r.get("temp_c") is not None]
   print("cpu total mean", round(st.mean(tot), 1), "| load", rows[-1].get("load"),
         "| temp max", max(temps) if temps else None,
         "| throttled", sorted({r.get("throttled_now") for r in rows}))
   EOF
   ```

2. **Pi bench run, `real`, after the user's `iii deploy dev --build`.**
   1. Stack started, disarmed, all sensors on, about 10 min.
   2. Check that the new recorder runs:
      - `pgrep -a flight_recorder`;
      - `<open flight>/logs/ros2_bag/recorder_parameters.yaml` exists;
      - `iii flight-data status` shows about 135 topics.
   3. Take the same summary of the open flight's `resources.jsonl`.
   4. Beside it, on the Pi:
      - `cat /proc/pressure/cpu /proc/pressure/io` (CPU against I/O
        stall);
      - `top -b -H -n 1 -o %CPU | head -40` (per thread, which shows
        executor threads);
      - `vcgencmd measure_clock arm`;
      - `vcgencmd get_throttled`;
      - the fan state:
        `cat /sys/class/thermal/cooling_device0/cur_state`, and
        `cat /sys/devices/platform/cooling_fan/hwmon/*/fan1_input` where
        the active cooler is fitted.
   5. Confirm `FASTDDS_BUILTIN_TRANSPORTS=DEFAULT` in `/etc/iii/runtime.env`.
      With `UDPv4` every Pi-local message goes through loopback UDP.
3. **What to expect and how to read it:**
   - `ros2_bag`: about 13 % of a core (was about 45 %). Above 20 % means the
     events executor did not take effect: check `pgrep` and the parameter
     file.
   - `micro_ros_agent`: unknown. If it is above about 25 %, the bridged
     100 Hz topics are the next defect. The data-neutral options there are
     limited (PX4 changes are not allowed), so it goes to the user as a
     decision.
   - `maneuver_controller`, `mission_executor`, `drone_frame_broadcaster`:
     if any is above about 15 % at rest, the per-sample work in
     `updateDroneLocation` or executor wakeups are the cause (see
     section 2, item 4).
   - `cable_camera`, `hough_transformer`, `mmwave`, `pl_mapper`: perception
     work. Report it; it is not waste.
   - Total CPU against load: if load stays above 4 while total CPU is under
     about 70 %, the load is I/O wait (PSI `io`), not CPU. The SD card's
     fsync pattern is then the next item.

## 5. Thermal note (for the engineer)

`vcgencmd get_throttled=0xe0000`. The "now" bits (0-3) were clear, and the
"since boot" bits were:

- bit 17: ARM frequency capping occurred;
- bit 18: throttling occurred;
- bit 19: the soft temperature limit was reached.

Bit 16 (under-voltage) was clear, so the power supply is fine. The SoC sat
at 76-80 °C under load 4.4-5.8.

A Raspberry Pi 5 starts lowering its clock at 80 °C and throttles hard at
85 °C. The official Active Cooler runs at full speed from 75 °C and normally
keeps a Pi 5 well below that under sustained 4-core load. A Pi sitting at
76-80 °C on the bench means one of these:

- the cooler is missing or not spinning;
- the cooler or its thermal pads make poor contact;
- the airframe enclosure gives it no airflow.

**This is a cooling problem to report**, independent of the CPU fix:

- Throttling lowers the clock, so the same work takes a larger share of
  the CPU, which in turn produces more heat.
- Flights in sun, with the enclosure closed, will run hotter than the bench.

The recorder fix removes about 0.3 of a core of work, which helps, but the
cooling must hold the Pi below 75 °C at the full flight load.

Suggested checks for the engineer:

1. Check that the cooler is fitted and spins: the fan's `fan1_input` RPM,
   and `cooling_device0/cur_state` 4 at 75 °C.
2. Check the pads' contact on the SoC and the PMIC.
3. Check the airflow path through the airframe enclosure (an inlet and an
   outlet, not recirculating).
4. After the fix, run a 15 min bench soak at the flight load, watching
   `temp_c` and `throttled_now` in `resources.jsonl`. The target is under
   75 °C, with no new bit 17-19 since boot.
