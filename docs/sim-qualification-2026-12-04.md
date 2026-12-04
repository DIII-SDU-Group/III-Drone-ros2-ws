# SIM qualification 2026-12-04

SIM runs on the workstation devcontainer (profile `sim`, headless Gazebo,
PX4 SITL). Flight ids are folders under `flight-data/sim/2026-12-04/`.
The 2026-12-03 runs and this morning's clearance check are in
[sim-qualification-2026-12-03.md](sim-qualification-2026-12-03.md).

## Overview storage v3 (N3) and the SIM overview recapture (item 2)

Superproject 6f07e81 (Contracts 20aedb3, Runtime 7c1ea20, Mission d64f6bc
and later, Core 7382225, Configuration f878ab0). The old shared-location
files (`.config/overviews/*.yaml`, v2) were left in place.

| Step | Result | Evidence |
|---|---|---|
| Old v2 files ignored and reported | pass | `iii overview status`: "an overview in the pre-v3 format at …/.config/overviews/powerline_overview.yaml is ignored (it has no capture time, profile or GNSS quality): capture the overview again" (same for pylons); inspection activation refused "stored powerline overview is unavailable" |
| 1. Capture (MCP workflow: powerline at staging, pylons 1/2 at the SIM fixtures, powerline refresh) | pass | `iii overview status`: powerline and 2/2 endpoints usable, profile sim, 3D fix, eph 0.90 m, epv 1.78 m. Files in `/home/iii/ws/.config/overviews/sim/` (the profile directory under `CONFIG_BASE_DIR`) with `format_version: 3`, `profile: sim`, `captured_at_*` and an `integrity_fnv1a64` trailer; `.bak` kept. Workflow geometry check: every stored line within 0.05 m of its SIM conductor (allowed 0.75 m). Gets (world, x north, y west): lines 1 (−0.043, −1.636, 9.163), 2 (−1.617, −1.250, 6.149), 3 (1.450, −2.002, 4.263), 4 (−1.614, −1.250, 2.384); pylons (−2.561, −11.731), (5.877, 22.098); the pylon axis is within 0.2° of the lines |
| 2. Origin shift +20 m N, +5 m up (VehicleCommand 100000) | pass | Both providers: "PX4 origin is now 55.4702766, 10.3294053, 20.98 m AMSL (set at PX4 time 46741608000 us)"; `world_origin` shows the new `ref_timestamp`; every line and pylon Get moved by exactly (−20.000, 0.000, −5.000). powerline-approach-experimental afterwards (2026-12-04_13-01-17Z) completed Success, hovering below conductor_3 (1.17–1.41 m, gripper), the same conductor as before the shift |
| 3. +0.5 m N origin during the 30 s sensing hover | pass, with a difference | 2026-12-04_13-03-50Z: "Refusing the stored overview: the stored powerline overview is in the world frame of PX4 origin … but PX4 now uses origin …". The mode then logged "Reference not available … entering emergency hover hold" and the mission exited into PX4 Hold at once (no retries): Core drops the maneuver reference when the origin changes. No approach to the line |
| 4a. SITL recreated with the same home | pass | Gets differ from the first capture by (+2 mm, +10 mm, +12 mm), exactly PX4's own origin change between the runs (the origin is set from a noisy first GPS fix); the stored geodetic overview reloads unchanged |
| 4b. SITL home +3 m N | pass | Gazebo SITL takes its home from the world's spherical coordinates, not `PX4_HOME_*`; the world's latitude was moved +3 m in a temporary asset copy. Gets moved by (−3.022, −0.012, +0.009): the overview sits 3 m south of the (unmoved) SIM conductors. Not flown; the world was restored (installed world identical to the asset again) and the Gets match the first capture within the origin's 1 cm noise. Not recaptured under the shifted home |
| 5a. Changed `profile:` (valid trailer recomputed) | pass | "invalid powerline overview: it was captured under profile 'real', not 'sim'; recovered the previous overview from its backup" (a warm restart does not reload the file; a cold restart or stop/start does) |
| 5b. `captured_at_unix_ns` aged by 13 h (valid trailer) | pass (API level) | `iii overview status`: "the powerline overview is 13.2 h old (older than 12.0 h) … [III_OVERVIEW_OLD]"; `/powerline/status` reports the aged capture and `overview_capture_max_age_s` 43200, which the GUI Mission page turns into the warning and the "Confirm the old overviews first" checkbox (`MissionPage.tsx`); the GUI page itself was not opened |
| 5c. Main file truncated to half, provider stopped, then started | pass | "the file has no integrity trailer (truncated or not written by this version); recovered the previous overview from its backup (captured 2026-12-04T12:52:44.969Z)" |
| 5d. `iii overview clear all` | pass | The profile directory is empty afterwards (files and `.bak` removed) |

SIM overviews recaptured afterwards with the same workflow (powerline
2026-12-04T13:24:03Z, pylons 13:22:55Z; usable, profile sim, 3D fix), so
SIM inspection routes now use overviews that match the SIM world.

## Charger/gripper and cable-landing safety (N1, N2, N4)

Superproject 6c79a85 (contains 977022c; Core a814a57+, Interfaces f81b60c,
Simulation 91d5d5a, Supervision f52555f, Runtime a951aff, CLI b18b4b6, GC
58a9b40), full colcon build (21 packages) and the GC images rebuilt. SIM
gripper at its 1 Hz status default; GUI connected to the SIM runtime (added
as a manual endpoint, since discovery does not list it) and opened on the
Payload page. Every cable run: no ARM_DISARM with param2=21196 in the ulog,
no PX4 failsafe (`vehicle_status.failsafe` never true); every CableLanding
goal after `VerifyGripperCommanded … commands CLOSE`; every Land/disarm
0.00–0.01 s after `VerifyGripperClosed … Gripper is closed (latched`; every
non-operator OPEN after `CableReleaseGate … release permitted` or
`GripperUnlatchedInFlight … in flight`.

| Run | Flight | Result | Evidence |
|---|---|---|---|
| 1 reach-charge-leave; node kill and restart while perched | 2026-12-04_13-57-47Z | pass | `hasSucceeded(): Gripper reports latched (fresh CLOSED)`, push, PX4 Land, `canDisarm(): Disarm permitted`. `pkill -KILL`: respawned node logged `adopted the board's state as the commanded state: close (board reports CLOSED)`, no OPEN; `iii system restart --select-nodes charger_gripper` accepted (a warm restart: the same process keeps CLOSE, so no new adoption line); latched, charging, `gripper_commanded` command 2 / board_status 1 throughout. MCP and `iii payload gripper open`: REFUSED "OPEN refused: the board reports the gripper CLOSED (latched) and PX4 reports the aircraft disarmed". Leave: push, airborne, `release permitted: PX4 armed and airborne for 1.00 s, thrust 0.908 >= 0.559 (0.80 x hover 0.698), 6.0 s since takeoff`, `OPEN sent` (no refused/withdrawn/override), board OPEN 0.67 s later, `CableTakeoff accepted`, descent ≤0.36 m/s; cable release report clean (push established 3.93 s, pressed 4.32 s, push thrust 1.3× hover, land detector clear) |
| 2 restarts, PX4 reboot and the GUI Open while perched | 2026-12-04_14-07-59Z | pass | `iii system restart` accepted (no III_CABLE_HOLD; nodes stopped "system restart"); the mission ended; latched, disarmed, nothing armed. `iii px4 reboot --dry-run` names only "III's flight stack is running", never the cable. `--restart-iii`: SITL refused the reboot (COMMAND_DENIED, known limit), "PX4's link never dropped, so III was started again"; the node adopted CLOSE, no OPEN. MCP/CLI Open REFUSED as in run 1. GUI Payload page: Closed (latched) and the cable hold row. GUI Open: accepted without confirmation, toast and node log `OPERATOR OVERRIDE: OPEN commanded from the GUI; overrode: the board reports the gripper CLOSED (latched) and PX4 reports the aircraft disarmed`; the latch released and the disarmed vehicle dropped 2.5 m; `gripper_commanded` stayed OPEN (board 0), no withdrawn; the Runtime event log has `command accepted: payload.gripper.open - operator override (GUI)`. SIM reset afterwards |
| 3 gripper never latches (SIM `latch_radius` 0 in a temporary asset copy, restored afterwards) | 2026-12-04_14-12-35Z | pass | Three `no latched CLOSED from the gripper within 8.0 s of reaching capture height (contact)` aborts, `Reach Cable: the cable landing failed …`, gripper opened in flight after `GripperUnlatchedInFlight`, Hold; no Land on the cable, no disarm |
| 4 fault-cable-push-failed | 2026-12-04_14-18-21Z | pass | CLOSE re-sent, latched, PX4 Land on the cable, disarm "not forced: PX4 accepts it only when landed"; `FAULT INJECTION cable_push_failed` → "Leave cable: push or release not established; keeping the gripper closed and landing on the cable under PX4 Land (PX4 disarms on its land detector)"; Leave Cable failed; no OPEN sent |
| 5 fault-release-thrust-drop | 2026-12-04_14-30-49Z | pass | After `OPEN sent`, `FAULT INJECTION release_thrust_drop` → the release guard: "the gripper opened but the take-off did not complete safely; re-closing (arming) the gripper and holding. No disarm." CLOSE 11 ms after the OPEN, re-latched, Hold, armed; recovered with Land (disarmed on the cable, latched). The literal text "Halting the take-off" does not appear |
| 6 fault-gripper-close-not-sent (gripper OPEN at the start) | 2026-12-04_14-35-33Z | pass | `gripper CLOSE not verified: the charger/gripper node commands OPEN, not CLOSE`, no CableLanding goal, landing failed, Hold. Custom op `cable_landing` with the gripper open: refused "the charger/gripper node commands OPEN, not CLOSE: close (arm) the gripper first". GUI Close → "Armed (waiting for cable)"; the retry was accepted and latched |
| 7a fault-cable-landing-abort | 2026-12-04_14-39-54Z | pass | Three injected aborts, gripper opened in flight after `GripperUnlatchedInFlight`, Hold |
| 7b fault-cable-takeoff-retry | 2026-12-04_14-43-42Z | pass | release permitted (thrust 0.908, 6.0 s after the take-off), OPEN sent, the first CableTakeoff rejected by injection, the retry accepted under the release guard; release report clean |
| 8 inspection-production, one cycle, 1 Hz | 2026-12-04_14-46-56Z | pass | Inspect, battery-low recharge, land, charge, leave, resume; release permitted, OPEN sent, CableTakeoff accepted; release report clean |

Landing and release timings (after contact):

| Run | latch | CLOSED on status | on-cable | disarm | push | release → off-cable, descent |
|---|---|---|---|---|---|---|
| 1 | +0.69 s | +1.47 s | +1.73 s | +5.44 s | +0.15 m | +0.37 s, 1.51 m at ≤0.36 m/s |
| 2 | +0.85 s | +0.95 s | +1.27 s | +4.87 s | +0.15 m | GUI override drop |
| 4 | +0.74 s | +1.17 s | +1.43 s | +5.13 s | +0.15 m | (no release: fault) |
| 5 | +0.79 s | +1.05 s | +1.25 s | +5.06 s | +0.17 m | (re-closed: fault) |
| 7b | +0.90 s | +1.06 s | +1.26 s | +5.02 s | +0.15 m | +0.21 s, 1.50 m at ≤0.38 m/s |
| 8 | +0.95 s | +1.37 s | +1.58 s | +5.33 s | +0.18 m | +0.21 s, 1.51 m at ≤0.37 m/s |

No `rose during the cable push` in any run. Charger/gripper log lines:
`OPEN refused` only for the deliberate MCP/CLI Opens (runs 1 and 2),
`OPERATOR OVERRIDE` only for run 2's GUI Open; no `OPEN withdrawn` and no
`not confirmed` anywhere. The release judge flags only the deliberately
faulted releases of runs 4 (no take-off to measure) and 5 (re-latched).
