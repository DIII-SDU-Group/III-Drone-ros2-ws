# Local CI on the workstation

## Purpose and authority boundary

`iii-local-ci` checks every new branch head of `DIII-SDU-Group/III-Drone-ros2-ws`
on the workstation (`ffn-u22`). It pulls: a systemd user timer runs a poll
every two minutes, the poll runs `git fetch` against `origin` with the
workstation's existing SSH key, and every new head is checked with the III test
suite (`scripts/workspace/run_iii_test_suite.sh`, see [testing](testing.md)) in
a throw-away container.

- It only fetches. It never pushes, never touches a branch, and needs no
  token, GitHub runner, webhook or Actions workflow.
- Nothing listens on the network: no port is published, and each slot's
  container sits on a private Docker bridge network of its own.
- It never touches the main checkout (`/home/ffn/Workspace/III-Drone-ros2-ws`)
  or another container (`eager_wilson`, `iii-integration*`, `iii-accept-*`, the
  research and ground-control services). It works in its own clones under
  `/home/ffn/iii-infra/ci/slots/` and its own containers
  `iii-local-ci-slot1` and `iii-local-ci-slot2`.
- It runs no SIM, no PX4 and no Pi command, and deploys nothing.
- Acceptance before a merge stays with N50's runner (`/home/ffn/iii-infra/accept`,
  see its `README.md`); the local CI is the early signal on every push.

## What runs for which branch

| Branch | Mode | What runs |
| --- | --- | --- |
| `deployment-infrastructure-redesign`, `int-*` | FULL | clean build, every test (slow ones included), submodule lock, GUI checks |
| every other branch (`ws-*`, feature branches) | FAST | incremental build, every test except the slow ones, GUI checks |
| `main`, `release`, `develop`, `dependabot/*`, `gh-pages`, `*-q` | none | excluded (`*-q` are `accept --rebase` results, already accepted in full) |

Each check also verifies the submodule lock (`scripts/git/verify_submodule_lock.sh`)
on the host before the suite. The patterns are fnmatch patterns in
`/home/ffn/iii-infra/ci/config.json` (`include`, `exclude`, `full`).

A branch whose suite script predates the FAST/FULL modes (no `--report-dir`)
runs its own suite as is; its result is then the one `suite` step.

## Isolation and resources

| What | Value |
| --- | --- |
| Containers | `iii-local-ci-slot<N>`, removed after each check (`docker run --rm --init`) |
| Networks | `iii-local-ci-slot<N>-net`, one private bridge per slot |
| ROS | `ROS_DOMAIN_ID=64`, `ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST`; every test process also takes a coordinated private domain |
| Gazebo | `GZ_PARTITION=iii-local-ci-slot<N>` |
| CPU and memory | 8 CPUs and 24 GB per check, half CPU weight (`--cpu-shares 512`), so interactive and SIM containers win contention |
| Concurrency | 2 checks at a time (2 slots), one check per branch |
| Image | `iii-local-ci-image:<hash>`: `Dockerfile.dev` plus the post-create dependencies (`scripts/ci/local_ci/Dockerfile.ci`), built by `build_ci_image.sh` only when its inputs change |
| ccache | `/home/ffn/iii-infra/ccache` (shared, N50's settings), else `ci/ccache` |
| SIM semaphore | while every slot of `/home/ffn/iii-infra/sim-slot` is taken, new checks wait (at most 30 min) |
| Timeouts | suite: FAST 45 min, FULL 120 min (the container is killed); the check's unit is stopped 30 min after that |

## Queueing

- The first poll after installation only records the current heads; checks
  start with the next push (or `iii-local-ci run`).
- A newer head of a branch replaces its queued older head. A running check
  finishes; the newer head is checked after it.
- FULL checks start before FAST ones, otherwise the oldest first.
- A head whose commit is older than 14 days is recorded but not checked.
- A branch deleted on `origin` loses its queued check; its results stay until
  retention removes them.
- Each check runs as a transient user unit `iii-local-ci-slot<N>-<time>-<sha>`.
  A finished check starts the next queued one at once. A check whose unit
  ended without a report (a crash, a reboot) is recorded as `FAIL` with
  `worker ended without a report` at the next poll.

## Results

```
/home/ffn/iii-infra/ci/
  status.txt                     one line per branch (and RUNNING/QUEUED lines)
  status.json                    the same, structured
  results/<branch>/LATEST        one-line summary of the branch's newest check
  results/<branch>/<sha>/RESULT  PASS or FAIL
  results/<branch>/<sha>/report.txt, report.json
  results/<branch>/<sha>/logs/   checkout, lock, image and suite logs
  results/<branch>/<sha>/suite/  per-stage logs, JUnit XML, summary.json/.txt
  log/iii-local-ci.log           poll and dispatch log (5 x 5 MB, rotated)
```

`<branch>` is URL-encoded (`feature/x` is `feature%2Fx`). Retention keeps the
newest 10 checks per branch, at most 30 days, and at most 10 GB in total; the
oldest go first. CI images beyond the newest three are removed.

A status line reads:

```
ws-foo 1a2b3c4d5 FAST PASS 312s failed=- finished=2026-12-10 11:02:13
int-x 9f8e7d6c5 FULL FAIL 1490s failed=suite,suite:ros_supervision finished=2026-12-10 11:40:02
```

## Commands

Read-only status (also over SSH from the laptop):

```bash
/home/ffn/iii-infra/ci/bin/iii-local-ci status
cat /home/ffn/iii-infra/ci/status.txt
cat /home/ffn/iii-infra/ci/results/<branch>/LATEST
systemctl --user list-timers iii-local-ci.timer
```

Check a branch now (its current head; `--mode` overrides FAST/FULL, `--sha`
pins a commit, `--wait` blocks until the result):

```bash
/home/ffn/iii-infra/ci/bin/iii-local-ci run ws-foo
/home/ffn/iii-infra/ci/bin/iii-local-ci run int-x --mode full --wait
```

## Install or update

From a checkout of this repository on the workstation:

```bash
scripts/ci/local_ci/install.sh
systemctl --user daemon-reload
systemctl --user enable --now iii-local-ci.timer
```

`install.sh` copies the tool and the image builder to
`/home/ffn/iii-infra/ci/bin`, writes `config.json` only if it is absent, and
writes the user units `iii-local-ci.service` (one poll) and
`iii-local-ci.timer`. The workstation user has lingering enabled, so the timer
runs without a login. An update takes effect at the next poll; running checks
are not interrupted.

A slot's first check clones the repository (objects borrowed from the main
checkout, then dissociated) and may build the image, so it takes some minutes
more than later checks.

## Stop conditions and recovery

- Pause the CI: `systemctl --user stop iii-local-ci.timer` (running checks
  finish). Stop running checks as well:
  `systemctl --user stop 'iii-local-ci-slot*'` (their containers are removed;
  the next poll records them as `FAIL`).
- No recent `last fetch` in `status.txt`:
  `journalctl --user -u iii-local-ci.service -n 50` and
  `systemctl --user list-timers iii-local-ci.timer`.
- Fetch failures are logged in `log/iii-local-ci.log` and retried at the next
  poll.
- A check stuck past its timeout is killed and reported as `FAIL` (suite exit
  124).
- A broken slot checkout: stop the timer and the slot's check, delete
  `/home/ffn/iii-infra/ci/slots/<N>`, start the timer; the next check clones it
  again.
