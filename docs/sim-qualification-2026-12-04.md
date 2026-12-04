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
