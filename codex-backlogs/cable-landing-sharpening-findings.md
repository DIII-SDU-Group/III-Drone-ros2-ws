# Cable Landing Sharpening Findings

This file captures the four current findings we want to work from for improving cable landing reliability. It intentionally excludes the separate contact-point/frame-origin finding for now.

## Incomplete

## Step-by-step Fix Trial Plan

Apply these one at a time, sorted by implementation complexity from lowest to highest. After each step, run the same rendered cable landing scenario from the same start positions and record whether the miss rate, retry count, yaw behavior, and final gripper contact improve.

### Step 1. Lower close-range perception cutoff

Goal:

- Keep close conductor points available to `pl_mapper` during final cable landing.

Implementation:

- Change `/perception/pl_mapper/min_point_dist` to approximately `0.10 m` in sim tracked defaults.
- Apply the same intended value to real tracked defaults if acceptable for the real mmWave sensor.
- Review `/perception/pl_mapper/strict_min_point_dist`; keep it valid relative to the manifest constraint and decide whether strict FOV should also allow close cable points.

Validation:

- Start from a known good cable landing scenario.
- Confirm logs/plots show the target conductor remains freshly measured when close to the gripper/mmWave frame.
- Confirm lowering the cutoff does not introduce obvious near-field clutter or self-reflection false positives.

### Step 2. Fix Hough best-distance update

Goal:

- Remove order-dependent Hough line selection that can corrupt powerline yaw.

Implementation:

- In `HoughTransformer::getBestLineIndex()`, update `best_dist` whenever `best_idx` is updated.
- Add or run a deterministic regression check with multiple candidate Hough lines.

Validation:

- Confirm selected candidate is the closest-to-center candidate according to the implemented metric.
- Confirm powerline yaw is stable across repeated runs with the same image/candidate ordering.

### Step 3. (dropped)

Step 3 replaced the near-cable truncation of the trajectory-generator landing
path. That path was removed (2026-12-09): cable landing always runs the line
PID, which keeps cross-line and yaw correction active down to capture.

### Step 4. (dropped)

Step 4 shaped the cable-landing target before the legacy MPC. It was dropped
when the MPC was removed (2026-12-09); the default `line_pid` landing already
controls only the cross-line and yaw errors, with along-cable control off.

### Step 5. Add focused debug telemetry and plots

Goal:

- Make each trial diagnosable without ad hoc CLI or code.

Implementation:

- Log or publish:
  - selected Hough candidate distance and yaw;
  - target conductor freshness/source;
  - raw and shaped target error decomposition;
  - final capture gripper-frame conductor position;
  - latch/closed state at each retry.
- Extend the existing rosbag/plot workflow to compare attempts before and after each step.

Validation:

- For each failed or retried landing, the recorded data should show whether the issue came from perception freshness, yaw selection, target shaping, final lateral correction, or gripper latch/contact.

### 1. (dropped)

Finding 1 concerned the truncation in the trajectory-generator landing path,
removed 2026-12-09; the line PID keeps lateral correction active to capture.

### 2. Perception can lose or bias the cable exactly when close

Current behavior:

- `pl_mapper` consumes mmWave point clouds only while running.
- Each point is converted into a temporary `SingleLine` and filtered by `SingleLine::IsInFOV()`.
- In sim config, `/perception/pl_mapper/min_point_dist` is currently `0.99` and `/perception/pl_mapper/strict_min_point_dist` is `1.0`.
- During cable landing, the target conductor is intentionally brought close to the gripper/mmWave frame. Near the final phase, this can put relevant points near or inside the minimum distance cutoff.
- `Powerline::Predict()` continues to predict existing line positions from drone motion, and inter-line positions can overwrite non-FOV line positions when `/perception/pl_mapper/overwrite_non_FOV_line_positions_from_inter_pos` is true.

Why this can cause misses:

- The controller needs the most accurate cable estimate during the final close-range phase.
- If fresh close cable points are filtered out by min-distance/FOV logic, the target can be predicted rather than measured exactly when precision matters most.
- Predicted/inter-line-updated positions can be good enough for approach, but biased by odometry, direction estimate, frame offsets, or stale geometry during contact.
- The line can still appear valid and visible enough for control while the actual conductor in the gripper frame is offset.

Code anchors:

- `src/III-Drone-Core/src/perception/pl_mapper_node/pl_mapper_node.cpp`
- `PowerlineMapperNode::mmWaveCallback()`
- `src/III-Drone-Core/src/perception/single_line.cpp`
- `SingleLine::IsInFOV()`
- `SingleLine::IsInFOVStrict()`
- `src/III-Drone-Core/src/perception/powerline.cpp`
- `Powerline::Predict()`
- `Powerline::UpdateNonFOVLines()`
- `/perception/pl_mapper/min_point_dist`
- `/perception/pl_mapper/strict_min_point_dist`
- `/perception/pl_mapper/use_inter_line_positions`
- `/perception/pl_mapper/overwrite_non_FOV_line_positions_from_inter_pos`

Suggested direction:

- Reduce the near-distance cutoff so the target conductor can remain measured closer to the mmWave sensor during cable landing.
- Publish target freshness/age and whether each line was updated by direct measurement, prediction, or inter-line inference.
- Consider freezing line identity while still allowing close-range target position updates for the matched target conductor.

Selected fix:

- Start with a direct parameter change rather than a new landing-specific perception mode.
- Reduce `/perception/pl_mapper/min_point_dist` from the current sim value of `0.99 m` to approximately `0.10 m`.
- Apply the same intent to the tracked real default if the sensor behavior supports it; current real default is `0.5 m`, which can still reject useful close-range conductor points.
- Keep `/perception/pl_mapper/strict_min_point_dist` consistent with the manifest constraint that it must be greater than or equal to `/perception/pl_mapper/min_point_dist`. It can remain more conservative if strict FOV is being used for line visibility/liveness, but it should be reviewed because `SingleLine::IsInFOVStrict()` also uses this near-distance gate.
- This change is low risk architecturally because `SingleLine::IsInFOV()` applies the cutoff directly as `position.norm() >= min_point_dist` in the mmWave frame; lowering it does not require mapper algorithm changes.
- Validation should confirm that close conductor points are not filtered during the final cable landing phase and that lowering the cutoff does not introduce obvious near-field clutter or self-reflection false positives.

Acceptance criteria:

- During the last cable-landing phase, target cable estimate remains based on fresh measurements whenever the conductor is physically visible to the sensor.
- Logs/diagnostic topic distinguish measured target updates from predicted/inter-line updates.
- Miss analysis can tell whether a failure came from stale perception, biased perception, or control error.

### 3. Hough line selection has a likely bug

Current behavior:

- `HoughTransformer::getBestLineIndex()` loops over Hough lines and computes distance from each candidate image line to the image center.
- It initializes `best_dist` to a large value and updates `best_idx` if `dist < best_dist`.
- The current implementation does not update `best_dist` inside that branch.

Why this can cause misses:

- Without updating `best_dist`, the selected line can become the last candidate that beats the initial large value, not the closest-to-center candidate.
- That can corrupt estimated powerline yaw.
- Powerline yaw feeds `pl_dir_computer`, `pl_mapper` projection plane, target matching, gripper alignment yaw, and cable-axis safety checks.
- Even if the system often works, this makes direction estimate selection fragile and image-order dependent.

Code anchors:

- `src/III-Drone-Core/src/perception/hough_transformer.cpp`
- `HoughTransformer::GetHoughLines()`
- `HoughTransformer::ComputeAngle()`
- `HoughTransformer::getBestLineIndex()`

Suggested direction:

- Fix `getBestLineIndex()` so `best_dist = dist` is updated with `best_idx`.
- Add a small unit test or deterministic image/candidate test for line selection.
- Longer term: replace single-line selection with robust aggregation such as weighted median orientation or RANSAC over multiple Hough candidates.

Selected fix:

- Implement the minimal Hough selection bug fix first.
- In `HoughTransformer::getBestLineIndex()`, when `dist < best_dist`, update both:
  - `best_idx = i`;
  - `best_dist = dist`.
- Add or run a deterministic regression check proving that, given multiple candidate Hough lines, the selected candidate is the one with the smallest center-distance metric.
- Do not change the broader Hough strategy in this sweep unless the minimal fix still leaves unstable yaw selection.

Acceptance criteria:

- Given multiple Hough candidates, the selected candidate is the one closest to the image center under the implemented metric.
- Powerline yaw no longer depends on candidate ordering except through the intended metric.
- A regression test catches the missing `best_dist` update.

### 4. (dropped)

Finding 4 concerned the legacy cable-landing MPC weighting and was dropped with
the MPC (2026-12-09).

## In Progress

None.

## Complete

None.
