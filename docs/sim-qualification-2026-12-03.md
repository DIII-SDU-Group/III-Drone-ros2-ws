# SIM qualification 2026-12-03

Flight ids are SIM flights under `flight-data/sim/2026-12-03/2026-12-03_<id>`.

SIM qualification of the 2026-12-03 field-laptop work: finished. Gate L3 (cable landing and take-off at 1 Hz board status) passes in SIM.

Everything below is committed and pushed on deployment-infrastructure-redesign (superproject head df1a22a; lock verified).

| Part / item | Flight id(s) | Result | Observed | Notes |
|---|---|---|---|---|
| 0 setup, unit tests | – | pass | Configuration 179, Core 438, Mission 320, Runtime 548, Supervision all, CLI 436 (4 skipped), MCP 75, baselines/network 33 (3 skipped) | 1 flaky Supervision test fixed (37cdbdc); Core TrackedObjectSuccessKeepsFallbackForExplicitHover is flaky on the baseline too (2/5), not fixed |
| 1 flight data on demand | 19-23-22Z (a, c), 19-25-28Z (g), 19-25-55Z (h), 19-26-02Z (k) | pass; (f) skip | check_flight_recorder_sim.py PASSED; SD card "61.9 GB free of 1967.3 GB; SDLOG_DIRS_MAX 7; 191 logs (9.8 GB)" (host disk in SITL) | QGC not running (headless), so no QGC check for (j). PX4 shows "Arming denied: Resolve system health failures first"; the event is "PX4 log download in progress". Four defects fixed, see below |
| 2 field-hover | 19-28-30Z | pass | 2.34–4.01 m, ≤0.06 m horizontal, 0.42 m/s vertical | activation was refused by the inspection preflight: fixed (47643a0) |
| 2 field-maneuvers | 19-34-07Z | pass | 202 s, ≤2.23 m horizontal, h-speed peak 0.49 m/s (p95 0.45) | |
| 2 field-cycle | 19-49-29Z (Proceed), 19-51-23Z (no Proceed) | pass | Proceed → 2.1 m shuttle; without it, lands after the 60 s hover; landing 0.03–0.04 m from take-off | second ground start did nothing: fixed (ea8b26a); registrations lost after a mission switch: fixed (5882acd) |
| 2 field-mode-loop | 19-53-02Z | pass | 4 rectangle modes, Hold ends it, peak 2.59 m (0.09 m corner overshoot), 0.49 m/s | |
| 2 RC switch | (field-hover) | pass | owned mode Field Hover (nav 26, executor 2) | |
| 3 degraded start | 20-10-42Z | pass | DEGRADED list with reasons; system_health active+degraded; inspection selection refused with capability reasons; field-hover flew; normal restart clean | custom hover completes at once (non-sustained, by Core design) |
| 4.1 battery-topic-missing | 20-13-54Z | pass | 5 WARNs, inspection started | |
| 4.2 battery voltage stale | 20-19-08Z | pass | ERROR, no recharge inside the window | ERROR flooded at 5 Hz: throttled to 1 per 5 s (6ae105a) |
| 4.3 battery_low recharge | 20-24-10Z | pass | battery_low ~67 s, Stay/Leave after 45 s, resumed | |
| 4.4 manual recharge | 20-31-08Z | pass | manual ~64 s, Leave after 30 s, resumed | recharge reason only on the blackboard, not logged |
| 4.5 charger status missing | 20-37-50Z | pass | 10 "Waiting for charger status", Leave at 60 s, resumed, cleared | |
| 4.6 powerline-not-detected | 20-45-19Z | pass | 24 failed detections, mode fails, Hold, cleared | |
| 4.7 cable-yaw-unsettled | 20-48-07Z | pass | 3 recoveries in ~51 s, Hold, cleared | |
| 4.8 cable-landing-abort | 20-50-26Z (50 Hz), 22-05-21Z (1 Hz) | pass | 3 attempts, no climb toward the conductor, Hold, cleared | revealed a Core stall (orphaned object session) after the run: fixed (b558ac6) |
| 4.9 cable-takeoff-retry | 22-26-57Z (1 Hz) | pass | injected rejection, retry took off, Hold, cleared | earlier attempts blocked by the Core stall and by my harness (see notes) |
| 4.10 powerline-approach | 21-17-20Z | pass | Hold after HoverByObject; no gripper, no landing | |
| 4.11 field-endurance-hover | 21-19-17Z | pass | 2.96 m, ≤0.06 m, Hold after ~10 min, landed 0.03 m from take-off | no PX4 low-battery warning possible (SIM battery clamped at 20 %) |
| 4 inspection-production | 21-29-49Z | pass | 4 waypoint paths, natural recharge (charged in 39.6 s), Stay/Leave from the API, 0 FAULT INJECTION lines | Recharge-now intent expired because battery-low fired at the same moment |
| 5 1 Hz default (C2) | – | done | status 1.000 Hz, SimBatteryCharge 50 Hz | 395df3e; launch test; real/opti_track untouched |
| 5 reach-charge-leave ×3 | 21-57-03Z, 22-00-16Z, 22-02-45Z (+21-48-49Z on the old tree) | pass | CLOSED +1.01…+1.43 s, on-cable +1.48…+1.90 s, disarm ≈+4.8 s, push +0.16 m; release off-cable +0.47 s, descent 1.5 m at −0.36 m/s | old tree: first CableTakeoff "Gripper is not open": retries widened (6ae105a) |
| 5 fault-cable-landing-abort 1 Hz | 22-05-21Z | pass | 3 attempts, no take-off rejections | |
| 5 fault-cable-takeoff-retry 1 Hz | 22-26-57Z | pass | CLOSED +0.80 s, on-cable +1.27 s, disarm +4.17 s, push +0.14 m; injected rejection, retry accepted; OPEN after 25 s, off-cable +0.52 s, −1.5 m at −0.37 m/s | |
| 5 inspection-production 1 cycle 1 Hz | 22-30-51Z | pass | CLOSED +0.88 s, on-cable +1.35 s, disarm +4.18 s, push +0.17 m; first CableTakeoff "Gripper is not open" 0.02 s after release, retry 0.5 s later accepted; off-cable +0.47 s; 0 FAULT INJECTION | |
| 5 vs 50 Hz | 20-31-08Z, 21-29-49Z (bags) | – | 50 Hz: CLOSED +0.80…0.86 s, on-cable +0.90…1.03 s, disarm +4.16…4.18 s, off-cable +0.21 s, push +0.14…0.17 m | 1 Hz adds up to ~1 s on CLOSED/on-cable and ~0.3 s on off-cable; the first CableTakeoff can lose the race (retries cover it) |
| 5 wind | 22-40-58Z | pass | default SIM wind 0 m/s; at 1.0 m/s: CLOSED +1.62 s, on-cable +2.10 s, push +0.15 m, first take-off rejected then retried, off-cable +0.48 s | wind reset to 0 |
| 6 viz start/status/stop | – | pass | domain 43 gets only the profile topics: radar 9.1 Hz (27.3 at source), compressed camera 4.5 Hz, no raw image (9.8 Hz at source), /tf | domain_bridge was missing from the running devcontainer (Dockerfile.dev has it; image older) — installed by apt; a container rebuild makes it permanent |
| 6 viz open | – | pass | RViz opens; forwarding off → "forwarding is off"; on → "data arrives (/tf)" | inside the devcontainer it was an internal error (exit 70): now a refusal naming the ground computer (4ed614f) |
| 6 viz play latest --profile flight | 22-40-58Z | pass | replays the flight-profile topics into RViz with sim time; playback stops with the CLI | RViz stays open (detached, by design) |
| 7.1 reboot with III running | – | pass | refused, names --restart-iii and iii system stop | |
| 7.2 --dry-run --restart-iii | – | pass | "stop III, reboot, wait for PX4, start III. Nothing was sent." | |
| 7.3 during custom-op hover | 22-44-50Z | pass | refused (armed ×2, custom op active, III running); --force and --force --restart-iii refused the same | |
| 7.4 stopped III, reboot | 22-51-41Z | fail (SITL) | PX4 SITL answers COMMAND_DENIED (built without CONFIG_BOARDCTL_RESET); PX4 stays up; CLI FAILED exit 30 after the 5 s refused-drop window; timeline px4_reboot 22:51:57.171 → px4_reboot_failed 22:52:02.202 (5.0 s); daemon journal has only the POST | no 120 s wait, no sim restart needed. Progress said "PX4 took the reboot" before failing: fixed (8d10d14). The reboot itself can only be qualified on hardware/HIL |
| 7.5 --restart-iii with III running | 22-51-41Z | pass after fix | stops III, reboot denied, then (fixed) starts III again: "PX4's link never dropped, so III was started again"; all nodes active | before the fix III stayed stopped (ca7aebc) |

Defects fixed (tests in each commit; each checked in isolation in SIM):
- Supervision 37cdbdc: arming lock released before a pull reports done (flaky test).
- Supervision c0f948f, CLI 314ab73: arming right after a pull works (release waits for PX4's arming check); an arm during a pull is a refusal, not a failure.
- Supervision bfe8769, CLI 5e97432: a pull right after a cut takes the flight that just ended.
- Workspace 446fb27: check_flight_recorder_sim.py pulls without --confirm.
- Runtime 47643a0: mission activation gates follow the mission's capabilities (field missions without inspection gates).
- Mission ea8b26a: a ground-start mission starts again after its last run landed.
- Mission 5882acd: unregistrations paced so a mission switch frees PX4's mode/arming-check slots.
- Core b558ac6: a CableTakeoff after an object hover retires the object session (no "maneuver reference unavailable" stall).
- Simulation 395df3e: SIM board status at 1 Hz, simulation/charge input at 50 Hz.
- Mission 6ae105a: Leave Cable take-off tries 8× (was 3), post-landing-failure gripper check 25× (was 10), charger-voltage ERRORs throttled.
- Runtime 32bd46c: px4.takeoff refused while on a cable (only the cable take-off leaves a cable).
- Runtime e6681c1: px4.arm refused while Custom Operation is still selected after a landing from it (PX4 reselects it on disarm; armed on the ground it spooled to hold a ground setpoint and PX4 reported in air). Field doc has an operator note: RC/QGC arming is not checked, select Position or Hold first.
- CLI 4ed614f: iii viz open/play inside the devcontainer names the ground computer.
- CLI 8d10d14: reboot progress no longer claims a refused reboot was taken.
- CLI ca7aebc: --restart-iii starts III again when PX4 refused and never left.
Superproject bumps: 07ec381, 8e9aa7d, 51c2c0e, 5fd2378, e213bed, 178f2bb, 61f9f7c, a2ff83f, 036ff78, 5b6f460, 3af93e5, df1a22a.

Not fixed (with evidence):
- Core TrackedObjectSuccessKeepsFallbackForExplicitHover flakes 2/5 on the baseline (test timing; not touched tonight).
- The Runtime API reports mission_active false while the executor runs native Land/Takeoff inside a mission (nav not "mission"). It misled my harness into a Hold on the cable (flight 22-08-44Z). A client that ends on mission_active alone will do the same; the GUI does not.
- SITL refuses every PX4 reboot, so the reboot/return path is unqualified in SIM.
- SIM battery clamps at 20 %: no PX4 low-battery warning in SIM.
- Recharge reason is not logged (blackboard only); Recharge-now can expire unnoticed when battery-low fires at the same moment (inspection-production 21-29-49Z).
- field-maneuvers / mode-loop: h-speed peak 0.49 m/s and a 0.09 m corner overshoot (within plan).
- domain_bridge is missing from the running devcontainer until it is rebuilt (installed by hand tonight).
- Mission select right after a daemon/API restart is refused ("custom-operation status is stale") for a few seconds: fail-safe, left as is.

User decisions needed: none.

Gate L3 verdict (cable landing/take-off at 1 Hz board status): PASS in SIM. Six 1 Hz cable landings (four reach-charge-leave, fault-cable-takeoff-retry, inspection-production) plus one at 1.0 m/s wind: every landing latched, CLOSED within ≤1.9 s and on-cable within ≤2.1 s, push ≤0.17 m, release and climb-down clean (off-cable ≤0.52 s after OPEN, 1.5 m descent at about −0.37 m/s). The first CableTakeoff loses the race with the 1 Hz status in about half of the runs. The real board's open service returns at once, so this race exists on the aircraft too; the 8 × 0.5 s retries cover it with margin (retry always accepted on the second try). fault-cable-landing-abort at 1 Hz holds below the line after 3 attempts. SIM does not model the real line, wind gusts or the real board's latencies, so L3 in the field still depends on the plan's per-landing gates.

## Follow-up fixes (night of 2026-12-03/04)

Every open item above was fixed and qualified in SIM in isolation.

| Item | Commits | SIM evidence |
|---|---|---|
| mission_active during native Land/Takeoff | Runtime 1127e20; superproject 356e47c | 2026-12-03_22-51-41Z: mission_active true from activation through the native Land onto the cable (nav land, executor 1), charging, cable take-off and resumed inspection; false at Hold with "no PX4 mode executor in charge (nav hold)" |
| Recharge reason logged; Recharge-now served by a battery-low recharge | Mission 9e520c9; superproject 68f07cf | 23-18-33Z: "Recharge starts: reason manual_trigger (Recharge now)". 23-25-32Z and 23-46-38Z: "Recharge starts: reason battery_low", then the Recharge-now sent 1 s later is "served by the battery_low recharge already under way"; its intent status ends completed with that detail; one recharge |
| SIM battery drains below 20 % | Gazebo-simulation-assets 3062502, Simulation 6be613f; superproject a498f25 | SIM_BAT_MIN_PCT 10 on the D4S SITL airframe (the paper airframe keeps 20 %). 23-58-25Z: field-endurance-hover from 100 % hovers at 3.02 m, PX4 low-battery warning at +258 s (15 %, 21.99 V), lands 0.03 m from the take-off point |
| Flaky Core test | Core 6482bec, Mission 66c1bc7, Configuration b89c773; superproject 641fe0f | Not timing: run directly, the test inherited domain 0 and the live SIM's maneuver controller reached it (3/6 failures beside the SIM). Every C++ test init now isolates its domain unless ctest's runner did. 20/20 direct runs on domain 0 beside the SIM |
| Wrapper re-read (Supervision 4be6ba4) | none needed | Warm restart of custom_operation after editing its installed YAML: "Process management command changed since the previous load", new command running (marker in its environment). --cold: the wrapper process is recreated and loads the new file fresh (no "changed since the previous load" line, since there is no previous load); the new command runs. File restored |

Remaining notes:
- SITL refuses every PX4 reboot, so the reboot/return path is qualified on HIL or hardware only.
- A take-off whose battery crosses PX4's low warning in its first second (a run started at 30 %) held PX4's Takeoff at about 2 m without completing. PX4 refuses to arm with that warning, so a field ground start cannot reach this.
- The devcontainer image predates domain_bridge in Dockerfile.dev; it was installed by hand, and a container rebuild makes it permanent.

## Clearance check with the real set's values (2026-12-04)

The real set's mission clearances (inspection, pylon end, pylon structure extent, top, horizontal: 3.0 m) and cable-aware clearance (2.5 m) were applied to SIM for the run only (Runtime API configuration apply) and restored afterwards; no parameter file changed permanently.

| Check | Flight | Result |
|---|---|---|
| inspection-production | 2026-12-04_10-29-45Z | Routes build (9 waypoints; 8 on each resume); no clearance or waypoint-provider failure; 2 recharge cycles, then 4+ laps. Route vs 2.0 m (2026-12-04_11-17-07Z): end climbs 2 m further in at each end (coverage 24.0 m vs 28.0 m of the ~34 m span), top crossings 12.21 m vs 11.21 m. Closest approach while following the route: 1.67 m (gripper to conductor_2, 6.2 m side leg at a pylon end); departure from the cable 2.61 m |
| reach-charge-leave-experimental | 2026-12-04_11-04-59Z | Clean; the departure to outside the clearance succeeded |
| powerline-approach-experimental | 2026-12-04_11-10-19Z | Success; closest 1.13 m (gripper), the designed hover below the target cable |
| Cable-aware fly-to | 2026-12-04_11-10-19Z | From 3.96 m off the lines: 2.0 m from conductor 3 refused (2.042 m < 2.5 m), 3.0 m succeeded (arrived 2.97 m). From 2.17 m below conductor 3 (where a cable take-off leaves the aircraft) the 3.0 m target failed: "generated trajectory violates cable clearance" |

Findings:
- SIM's stored pylon overview (`.config/overviews/pylon_overview.yaml`, 2026-09-08) is ~7 m and 7.4° off the current SIM conductors. The route takes the pylon span as its corridor axis, so the 6.2 m side leg converges on conductor_2: 0.63 m at the SIM's 2.0 m clearances, 1.67 m at 3.0 m. Nothing checks the pylon axis against the perceived line direction (logged at INFO only).
- A cable-aware fly-to that starts inside the clearance fails although the planner's A* allows the escape; an offline reproduction passes, so the cause is still open. Field workaround: plain fly-to or Hold to step out first.
- Flight-data retention deletes every flight while free disk space is below 15 GB; a nearly full workstation disk removed all of 2026-12-03's SIM flight data.
