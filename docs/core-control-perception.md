# Core Control And Perception Details

## 1. Package: `iii_drone_core`

`iii_drone_core` provides a shared C++ library (`iii_drone_lib`) plus multiple executable nodes.

## 2. Executable Nodes

1. `hough_transformer`
- Ingests cable camera stream.
- Computes cable angle-like features.
- Publishes status and angle outputs.
- Exposes start/stop `SystemCommand` service.

2. `pl_dir_computer`
- Consumes hough output and powerline estimates.
- Publishes orientation/quaternion and status.
- Exposes `SystemCommand` service.

3. `pl_mapper`
- Fuses mmWave point cloud + direction state into mapped powerline representation.
- Publishes `Powerline` and several debug point clouds.
- Exposes `PLMapperCommand` service (start/stop/pause/freeze behavior).
- Provides internal prediction loop with configurable period.

4. `trajectory_generator`
- Computes reference trajectories by jerk-bounded interpolation
  (`/control/trajectory_interpolator/*`), with the bounded positional mode for
  object tracking, a fixed-target quintic for cable takeoff and the A* + LLS
  planner for cable-aware flights (`/control/trajectory_generator/cable_aware_*`).
- Supports different trajectory modes for maneuver contexts. The legacy MATLAB
  MPC and its `MPC_*`/`*_use_mpc` parameters were removed in December 2026.

5. `maneuver_controller`
- Central maneuver action server host.
- Includes action servers for:
  - hover/hover by object/hover on cable
  - fly to position/fly to object
  - cable landing/cable takeoff
- Publishes maneuver queue/current status and references.
- Uses scheduler and combined drone awareness logic.

6. `drone_frame_broadcaster`
- Converts PX4 odometry into frame transform updates.
- Publishes liveness heartbeat topic used by supervision monitoring.

## 3. Shared Library Structure

`iii_drone_lib` contains:
- perception primitives (`Powerline`, `SingleLine`, Hough support)
- control primitives (`State`, `Reference`, trajectory/interpolator)
- maneuver framework (`maneuver_server`, scheduler, queue)
- adapters for ROS/PX4/message conversion
- utility types and timing/history helpers

## 4. Adapter Layer Role

Adapters abstract conversion between:
- internal math/state representations
- ROS2 custom interfaces (`iii_drone_interfaces`)
- PX4 message types (`px4_msgs`)

This adapter layer is heavily used by maneuver and mission logic, reducing direct message-handling noise in algorithm classes.

## 5. Control Stack Character

The control stack is action-centric and scheduler-based:
- maneuvers register, queue, execute, and report status
- reference retrieval is service-driven (`GetReference` path)
- mission layer requests high-level maneuvers; core translates into references/setpoints

## 6. Perception Stack Character

Perception stack is staged:
- image-derived orientation signal
- orientation processing/fusion
- pointcloud-based line mapping with temporal persistence and state transitions

`pl_mapper` state management appears central to mission landing workflows (explicit BT commands to start/pause/freeze/stop mapper).

### 6.1 PL mapper: one radar scan to the tracked lines

`Powerline::UpdateLines` (`src/perception/powerline.cpp`) runs once per radar
scan, on the points that passed the field-of-view gate (`min_point_dist`,
`max_point_dist`, `view_cone_slope`) in the drone frame:

1. Each point is projected onto the plane perpendicular to the power-line
   direction (from `pl_dir_computer`), so a cable is one point in that plane.
2. **Grouping.** Projected points closer than
   `/perception/pl_mapper/point_cluster_radius` to each other, directly or
   through a chain of points (single linkage), are one cable. Each group gives
   one measurement, its centroid. The radar often returns two or more points
   from one conductor in one scan: split detections, a thick conductor, a bundle
   or multipath. The radar profile reports a second object in the same range bin
   at another angle (`multiObjBeamForming`).
3. **Matching.** Each measurement-line pair closer than `matching_line_max_dist`
   is a candidate. Candidates are taken nearest first, one measurement per line
   and one line per measurement. A matched line runs its Kalman update
   (`kf_r`; `kf_q` is added on each 25 ms prediction) and its alive count
   rises by 2.
4. **New lines.** A measurement left over registers a new line, up to
   `max_lines`, unless a line lies closer than
   `/perception/pl_mapper/new_line_exclusion_radius`. In that case the
   measurement is dropped, not added to that line. A leftover measurement lost
   its line to a nearer one in the same scan, so with
   `new_line_exclusion_radius` ≤ `matching_line_max_dist` that line already had
   its one update in that scan. Each line keeps one Kalman update and one
   alive-count step per scan.

A new line starts at alive count (`alive_cnt_low_thresh` +
`alive_cnt_high_thresh`) / 2. Every scan takes 1 off each line inside the
strict field of view (`strict_*`), and a line is removed at
`alive_cnt_low_thresh`. A line is published (`powerline`, `points_est`) from
`alive_cnt_high_thresh` on. Lines outside the field of view keep their place
through the inter-line positions (`use_inter_line_positions`).

Without grouping, the extra returns of one cable each registered a new line.
When that happened in every scan, the duplicate was fed, became visible and
could be picked as a target conductor. The replay of the 2026-12-04 and
2026-12-08 field bags shows the effect. Without the two radii, a pair of
visible lines closer than 1 m existed 50–99 % of the time, with 5.0–5.7
visible lines on average. With the defaults, it existed 0 % of the time, with
3.2–4.4 visible lines, as many as the separate objects in each scan.
In a live replay of the 2026-12-08 14:36 P2 approach flight (470 s to the
end: on the ground under the conductors, takeoff, approach, landing) through
the current node, the share was 74.9 % in the recorded output and 0.0 % in
the new one (4.6 and 4.4 visible lines on average). The one-off script that
shows both side by side in RViz, `scripts/oneoff/pl_mapper_compare.sh`, is
kept for reference only and is not maintained.

| Parameter | Default (real, sim) | 0 means |
| --- | --- | --- |
| `point_cluster_radius` | 0.6 m | no grouping, every point is a measurement |
| `new_line_exclusion_radius` | 1.0 m | every leftover measurement may register a line |

With both radii at 0 the association is exactly the one before. Both are
runtime-changeable like the other `pl_mapper` parameters and are read on
every scan.

How the defaults were chosen:

- The radar's range resolution is about 4.4 cm (a 3.4 GHz sweep). Its angular
  resolution is coarse (about 29° for the AOP array), so one conductor's
  returns spread across the cable. The angle errors are a few degrees, which at
  5–9 m is 0.4–0.7 m.
- In the 2026-12-04 and 2026-12-08 bags, the returns of one object were
  0.1–0.8 m apart within a scan. Separate objects were 1.45 m apart or more.
  Single linkage at 0.6 m groups the chained returns of one object.
- Bundled sub-conductors, about 0.3–0.5 m apart, **merge into one cable** at
  0.6 m. Each bundle is one line at its centre, which is the intended result.
- Keep `point_cluster_radius` below half the narrowest phase spacing, so that
  one stray point between two phases cannot chain them. Keep
  `new_line_exclusion_radius` below the narrowest phase spacing, minus the
  line-estimate error, and at most `matching_line_max_dist`. On a line whose
  phases are closer than about 1.2 m, lower both. A real neighbouring
  conductor that never appears as a line is the sign that a radius is too
  large.

Grouping comes before matching, and line identities are unchanged.
`SelectTargetLine`, the overview capture's stability gate (the same visible
line ids in consecutive samples) and `CombinedDroneAwarenessHandler` (the
target and on-cable line by id) only see fewer duplicate lines. A duplicate
that already exists gets no more measurements while its cable's group feeds
the nearer line. It ages out in view.

## 7. Stored Overviews (Mission Package)

The PL mapper's live powerline estimate is in the `world` frame, PX4's local
frame about its EKF origin (x north, y west, z up). The stored overviews made
from it live in `iii_drone_mission`, in `powerline_overview_provider` and
`pylon_overview_provider`. They store the powerline overview and the pylon
endpoints in WGS84 per runtime profile, and project them into the current PX4
origin's world frame on every read, with PX4's own map projection. The
mission's waypoint providers and VerifyPowerlineDetected check that origin
again at use time. Operator behaviour, the capture gate, durability and the
RTK base-session procedure:
[Stored overviews](field-inspection-operations.md#stored-overviews).

