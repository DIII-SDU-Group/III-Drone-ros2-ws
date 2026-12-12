#!/usr/bin/env bash

set -uo pipefail

usage() {
  cat <<'USAGE'
NAME
  run_iii_test_suite.sh - run the workspace-owned III package test suite

SYNOPSIS
  scripts/workspace/run_iii_test_suite.sh [--fast | --full] [--jobs N]
                                          [--report-dir DIR] [--no-build]

DESCRIPTION
  Runs the curated III-only test suite for this workspace, after a build
  (an interface package whose set of .msg/.srv/.action files changed is
  cleaned first: scripts/build/clean_stale_interfaces.py):
  - ROS package tests for every III package via `colcon test` (C++ tests
    through ctest, Python packages through pytest). The III packages are found,
    not listed: every package `colcon list` finds under src/ except those of the
    forked and third-party submodules (scripts/workspace/suite_plan.py)
  - generated TypeScript contract freshness check
  - GUI v2 frontend lint, typecheck, unit tests, and production build
  - top-level integration pytest suite under `tests/`
  - workspace tooling pytest suite under `scripts/workspace` (iii-dev, HIL
    coordinator/launcher, peer resolution; children, Docker, tmux, SSH and
    the Pi are faked, so no live HIL/SIM runtime is touched)
  - local CI tool tests under `scripts/ci`
  - CLI pytest suite under `tools/III-Drone-CLI/test`
  - MCP pytest suite under `tools/III-Drone-MCP/test`
  - last, alone: the ctest tests labelled `timing` (real-time logic on
    wall-clock deadlines)

  The ROS packages (in two lanes balanced by their measured durations), the
  pytest suites and the GUI checks run concurrently; a package whose test
  conftest handles PYTEST_XDIST_WORKER runs on pytest-xdist workers (`-n`,
  `--dist loadgroup`); ctest runs with `-j`. Every stage runs in a ROS domain
  taken through domain_coordinator and a Gazebo partition of its own, and every
  pytest process and ctest test takes a coordinated domain of its own on top,
  so nothing running in parallel shares a graph.
  Without pytest-xdist (a devcontainer built before it was added to
  Dockerfile.dev) the pytest suites run serially, with a warning.

  This script intentionally excludes third-party package tests.

MODES
  --fast  (default) The inner-loop suite. Skips the tests marked slow: pytest
          tests marked `slow` (`dry_configure`, the real-ROS configure of
          every managed node of every profile) and ctest tests labelled `slow`
          (a single test over a minute). Everything else runs.
  --full  Acceptance and CI. Runs everything, including the slow tests, and
          verifies the submodule lock (scripts/git/verify_submodule_lock.sh).

OPTIONS
  --jobs N        Parallel workers per suite (default: $III_TEST_JOBS, else
                  the container's CPU quota, else nproc).
  --report-dir D  Where per-stage logs, JUnit XML and summary.json/.txt go
                  (default: log/iii-test-suite/<UTC>-<mode>).
  --no-build      Skip the colcon build (the install space must be current).
  --repeat P:N    Run package P's suite N times, in a lane of its own beside the
                  others (hunting or disproving a flake under the parallel load).

EXIT STATUS
  0 when every stage passed, 1 otherwise. Every stage runs even after an
  earlier one failed (except that tests do not run after a failed build); the
  summary lists each stage's result, time and log.
USAGE
}

mode=fast
jobs="${III_TEST_JOBS:-}"
report_dir=""
do_build=1
repeat_package=""
repeat_count=0
while (($#)); do
  case "$1" in
    --fast) mode=fast ;;
    --full) mode=full ;;
    --jobs) jobs="${2:?--jobs needs a value}"; shift ;;
    --report-dir) report_dir="${2:?--report-dir needs a value}"; shift ;;
    --no-build) do_build=0 ;;
    --repeat)
      repeat_package="${2%%:*}"; repeat_count="${2##*:}"; shift
      [[ -n "$repeat_package" && "$repeat_count" =~ ^[0-9]+$ ]] || { echo "--repeat needs PACKAGE:N" >&2; exit 2; }
      ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

workspace_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
workspace_root="$(cd "${workspace_root}/.." && pwd)"
cd "${workspace_root}"

cpu_quota_jobs() {
  # cgroup v2 CPU quota ("max 100000" when unlimited), rounded up.
  local quota period
  if read -r quota period 2>/dev/null </sys/fs/cgroup/cpu.max && [[ "$quota" != max ]]; then
    echo $(((quota + period - 1) / period))
  fi
}
if [[ -z "$jobs" ]]; then
  jobs="$(cpu_quota_jobs)"
  [[ -n "$jobs" ]] || jobs="$(nproc)"
fi
((jobs >= 1)) || jobs=1

if [[ -z "$report_dir" ]]; then
  report_dir="log/iii-test-suite/$(date -u +%Y%m%dT%H%M%SZ)-${mode}"
fi
mkdir -p "${report_dir}/junit" "${report_dir}/.stages"
report_dir="$(cd "${report_dir}" && pwd)"

if [[ -n "${ROS_DISTRO:-}" ]] && [[ -f "/opt/ros/${ROS_DISTRO}/setup.sh" ]]; then
  set +u
  # The selected ROS distribution is resolved by the guarded path above.
  # shellcheck disable=SC1090
  . "/opt/ros/${ROS_DISTRO}/setup.sh"
  set -u
elif [[ -f "/opt/ros/jazzy/setup.sh" ]]; then
  set +u
  . "/opt/ros/jazzy/setup.sh"
  set -u
fi

# The III-owned packages: every package colcon lists under src/ except those of
# the forked and third-party submodules (CLAUDE.md 5.2, 5.3) and example_*
# (scripts/workspace/suite_plan.py). A new III package or repository is built
# and tested without editing this script.
mapfile -t packages < <(python3 scripts/workspace/suite_plan.py packages </dev/null)
if (( ${#packages[@]} == 0 )); then
  echo "no III packages found by colcon list under src/" >&2
  exit 2
fi

# Pytest selection and parallelism.
# ctest tests labelled `timing` (real-time logic on wall-clock deadlines) run
# in a last stage of their own, after every other test, so the parallel load
# cannot starve them.
# pytest tests marked `timing` (wall-clock judgements) likewise run last, alone.
marker_args=(-m "not timing")
timing_markers=(-m "timing")
ctest_select=(-LE timing)
timing_select=(-L timing)
if [[ "$mode" == fast ]]; then
  marker_args=(-m "not slow and not timing")
  timing_markers=(-m "timing and not slow")
  ctest_select=(-LE "slow|timing")
  timing_select=(-L timing -LE slow)
fi
xdist_args=()
if python3 -c 'import xdist' >/dev/null 2>&1; then
  xdist_args=(-n "$jobs" --dist loadgroup)
else
  echo "WARNING: pytest-xdist is not installed (python3-pytest-xdist, in Dockerfile.dev);" \
       "the pytest suites run serially. Rebuild the devcontainer to get the parallel suite." >&2
fi

stage_started=()
run_stage() { # <name> <command...>: run, log and record one stage
  local name="$1"; shift
  local log="${report_dir}/${name}.log"
  local start end rc
  start=$(date +%s%N)
  {
    printf '$'; printf ' %q' "$@"; printf '\n'
  } >"$log"
  "$@" >>"$log" 2>&1
  rc=$?
  end=$(date +%s%N)
  printf '%s %s %s\n' "$rc" "$(((end - start) / 1000000))" "${name}.log" >"${report_dir}/.stages/${name}"
  printf '[%s] %-28s %s %6.1fs\n' "$(date +%H:%M:%S)" "$name" "$([[ $rc == 0 ]] && echo PASS || echo "FAIL($rc)")" \
    "$(awk -v ms=$(((end - start) / 1000000)) 'BEGIN { print ms / 1000 }')"
  return "$rc"
}

skip_stage() { # <name> <reason>
  printf '%s\n' "$2" >"${report_dir}/$1.log"
  printf '%s %s %s\n' 1 0 "$1.log" >"${report_dir}/.stages/$1"
  printf '[%s] %-28s SKIPPED (%s)\n' "$(date +%H:%M:%S)" "$1" "$2"
}

write_summary() {
  python3 - "$report_dir" "$mode" "$jobs" "$suite_start" <<'PY'
import json, sys, time
from pathlib import Path
report, mode, jobs, start = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
stages = []
for path in sorted((report / ".stages").iterdir(), key=lambda p: p.stat().st_mtime):
    rc, ms, log = path.read_text().split()
    stages.append({"name": path.name, "rc": int(rc), "seconds": round(int(ms) / 1000, 1), "log": log})
result = "PASS" if stages and all(s["rc"] == 0 for s in stages) else "FAIL"
wall = round(time.time() - start, 1)
summary = {"mode": mode, "jobs": jobs, "result": result, "wall_seconds": wall, "stages": stages}
(report / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
lines = [f"{result} {mode.upper()} suite in {wall:.0f}s ({jobs} jobs)"]
lines += [f"  {s['name']:<28} {'PASS' if s['rc'] == 0 else 'FAIL'} {s['seconds']:>7.1f}s  {s['log']}" for s in stages]
(report / "summary.txt").write_text("\n".join(lines) + "\n")
print("\n".join(lines))
PY
}

suite_start=$(date +%s)
echo "III test suite: ${mode^^} mode, ${jobs} jobs, report in ${report_dir}"
if [[ "$mode" == fast ]]; then
  echo "FAST mode skips the slow tests; run --full for acceptance."
fi

# ---------------------------------------------------------------- build
has_stale_colcon_prefix=0
if [[ -f install/setup.sh ]]; then
  install_prefix="$(sed -n 's/^_colcon_prefix_chain_sh_COLCON_CURRENT_PREFIX=//p' install/setup.sh | head -n 1 | tr -d '"')"
  if [[ -n "$install_prefix" && "$install_prefix" != "${workspace_root}/install" ]]; then
    has_stale_colcon_prefix=1
  fi
fi

while IFS= read -r cache_file; do
  cache_source_dir="$(sed -n 's/^CMAKE_HOME_DIRECTORY:INTERNAL=//p' "$cache_file")"
  if [[ -n "$cache_source_dir" && "$cache_source_dir" != "${workspace_root}"/* ]]; then
    has_stale_colcon_prefix=1
    break
  fi
done < <(find build -name CMakeCache.txt -print 2>/dev/null)

if (( has_stale_colcon_prefix == 1 )); then
  echo "Detected stale colcon build/install metadata from a different workspace path."
  echo "Cleaning build/, install/, and log/ before rebuilding test targets."
  rm -rf build install log
  mkdir -p "${report_dir}/junit" "${report_dir}/.stages"
fi

build_ok=1
if (( do_build )); then
  # An interface package whose set of .msg/.srv/.action files changed is
  # rebuilt from scratch: an incremental build keeps the old set's generated
  # type support (docs/build-and-environments.md).
  run_stage interfaces_check python3 scripts/build/clean_stale_interfaces.py \
    --workspace "${workspace_root}" --build-base build --install-base install || build_ok=0
  run_stage build env MAKEFLAGS="${MAKEFLAGS:--j${jobs}}" colcon build \
    --base-paths src \
    --parallel-workers "$(( jobs < 6 ? jobs : 6 ))" \
    --packages-up-to \
    "${packages[@]}" || build_ok=0
fi

if [[ "$mode" == full ]]; then
  run_stage submodule_lock ./scripts/git/verify_submodule_lock.sh &
fi

# ----------------------------------------------------------------- tests
parallel_args() { # <parallel|serial>: pytest-xdist arguments for a suite
  # Without pytest-xdist there are none: printf with no arguments would still
  # print one empty line, an empty path argument, and pytest would collect the
  # whole workspace (PX4-Autopilot included) instead of the suite's paths.
  if [[ "$1" == parallel ]] && (( ${#xdist_args[@]} )); then
    printf '%s\n' "${xdist_args[@]}"
  fi
}

ros_package_stage() { # <package> <parallel|serial>: colcon test of one package, then its results
  local pkg="$1" xdist=()
  mapfile -t xdist < <(parallel_args "$2")
  # Results of tests a previous (e.g. full) run executed must not be reported.
  rm -rf "build/${pkg:?}/test_results" "build/${pkg:?}/pytest.xml"
  local rc=0
  python3 scripts/workspace/suite_plan.py isolate "${pkg}" -- \
  colcon --log-base "${report_dir}/colcon-log/${pkg}" test \
    --base-paths src \
    --packages-select "$pkg" \
    --return-code-on-test-failure \
    --event-handlers console_direct+ \
    --ctest-args -j "$jobs" --output-on-failure "${ctest_select[@]}" \
    --pytest-args "${xdist[@]}" "${marker_args[@]}" --durations=25 || rc=$?
  colcon test-result --test-result-base "build/${pkg}" --verbose || rc=$((rc ? rc : 1))
  mkdir -p "${report_dir}/junit/${pkg}"
  find "build/${pkg}" \( -path "build/${pkg}/test_results/*" -o -name pytest.xml \) -name '*.xml' \
    -exec cp {} "${report_dir}/junit/${pkg}/" \;
  return "$rc"
}

timing_stage() { # <package...>: the timing-labelled ctest tests, alone
  python3 scripts/workspace/suite_plan.py isolate timing -- \
  colcon --log-base "${report_dir}/colcon-log/timing" test \
    --base-paths src \
    --packages-select "$@" \
    --return-code-on-test-failure \
    --event-handlers console_direct+ \
    --ctest-args -j "$jobs" --output-on-failure "${timing_select[@]}" \
    --pytest-args "${timing_markers[@]}"
  local rc=$?
  local pkg
  for pkg in "$@"; do
    mkdir -p "${report_dir}/junit/${pkg}"
    find "build/${pkg}/test_results" -name '*.xml' -exec cp {} "${report_dir}/junit/${pkg}/" \; 2>/dev/null
  done
  return "$rc"
}

pytest_timing_stage() { # the pytest suites' tests marked timing, one suite after another
  local rc=0 suite_rc pythonpath target junit_name
  for target in "tests|" "scripts/workspace|" "scripts/ci|" \
                "tools/III-Drone-CLI/test|${workspace_root}/tools/III-Drone-CLI" \
                "tools/III-Drone-MCP/test|${workspace_root}/tools/III-Drone-MCP"; do
    pythonpath="${target#*|}"
    junit_name="${target%%|*}"
    junit_name="${junit_name//\//_}"
    PYTHONPATH="${pythonpath}${pythonpath:+${PYTHONPATH:+:}}${PYTHONPATH:-}" \
      python3 scripts/workspace/suite_plan.py isolate timing-pytest -- python3 -m pytest "${target%%|*}" \
      "${timing_markers[@]}" -p no:cacheprovider --junitxml="${report_dir}/junit/pytest_timing_${junit_name}.xml"
    suite_rc=$?
    # 5: no test of this suite is marked timing.
    if (( suite_rc != 0 && suite_rc != 5 )); then rc=$suite_rc; fi
  done
  return "$rc"
}

pytest_stage() { # <name> <parallel|serial> <pythonpath-or-empty> <paths...>
  local name="$1" xdist=() pythonpath="$3"
  mapfile -t xdist < <(parallel_args "$2")
  shift 3
  PYTHONPATH="${pythonpath}${pythonpath:+${PYTHONPATH:+:}}${PYTHONPATH:-}" \
    python3 scripts/workspace/suite_plan.py isolate "${name}" -- python3 -m pytest "$@" "${xdist[@]}" "${marker_args[@]}" --durations=25 \
    --junitxml="${report_dir}/junit/${name}.xml" -o junit_family=xunit2
}

frontend_stages() {
  local node_bin
  node_bin="$(ensure_node)" || { skip_stage gui_npm_ci "no Node.js toolchain"; return 1; }
  PATH="${node_bin}:${PATH}"
  local npm_prefix=(npm --prefix src/III-Drone-GC/frontend)
  run_stage gui_npm_ci "${npm_prefix[@]}" ci --no-audit --no-fund || return 1
  run_stage gui_contracts "${npm_prefix[@]}" run contracts:check
  run_stage gui_lint "${npm_prefix[@]}" run lint
  run_stage gui_typecheck "${npm_prefix[@]}" run typecheck
  run_stage gui_test "${npm_prefix[@]}" test
  run_stage gui_build "${npm_prefix[@]}" run build
}

ensure_node() { # prints the directory that holds npm
  if command -v npm >/dev/null 2>&1; then
    dirname "$(command -v npm)"
    return 0
  fi
  local node_version="${III_NODE_VERSION:-22.21.1}" node_arch
  case "$(uname -m)" in
    x86_64|amd64) node_arch="x64" ;;
    aarch64|arm64) node_arch="arm64" ;;
    *) echo "Unsupported architecture for automatic Node.js download: $(uname -m)" >&2; return 1 ;;
  esac
  local node_dist="node-v${node_version}-linux-${node_arch}"
  local node_dir="${workspace_root}/.cache/${node_dist}"
  if [[ ! -x "${node_dir}/bin/npm" ]]; then
    mkdir -p "${workspace_root}/.cache"
    curl -fsSL "https://nodejs.org/dist/v${node_version}/${node_dist}.tar.xz" \
      | tar -xJ -C "${workspace_root}/.cache" || return 1
  fi
  echo "${node_dir}/bin"
}

if (( build_ok )); then
  set +u
  . install/setup.sh
  set -u

  # Three lanes run at the same time: the C++ packages one after another (each
  # ctest -j), the Python suites one after another (each on pytest-xdist
  # workers when large enough to gain from them), and the light frontend
  # checks. The load stays near twice the jobs: timing tests (rates, stalls,
  # deadlines) keep their margins, which running every suite at once did not.
  # The packages' lanes (suite_plan.py: balanced by measured durations, a new
  # package included): C++ and Python suites run at once, each package's suite
  # in a ROS domain and Gazebo partition of its own.
  mapfile -t lanes < <(python3 scripts/workspace/suite_plan.py lanes "--${mode}" </dev/null)
  lane_stages() { # <package:mode ...>
    local entry
    for entry in "$@"; do
      [[ "${entry%%:*}" == "$repeat_package" ]] && continue  # in its own lane (--repeat)
      run_stage "ros_${entry%%:*}" ros_package_stage "${entry%%:*}" "${entry##*:}"
    done
  }
  read -r -a cpp_lane <<<"${lanes[0]#cpp }"
  read -r -a python_lane <<<"${lanes[1]#python }"
  read -r -a cmake_packages <<<"${lanes[2]#cmake }"
  read -r -a timing_python_packages <<<"${lanes[3]#timing-python}"

  ( lane_stages "${cpp_lane[@]}" ) &

  if [[ -n "$repeat_package" ]]; then
    (
      repeat_mode=serial
      for entry in "${cpp_lane[@]}" "${python_lane[@]}"; do
        [[ "${entry%%:*}" == "$repeat_package" ]] && repeat_mode="${entry##*:}"
      done
      for ((i = 1; i <= repeat_count; i++)); do
        run_stage "ros_${repeat_package}_run${i}" ros_package_stage "$repeat_package" "$repeat_mode"
      done
    ) &
  fi

  (
    lane_stages "${python_lane[@]}"
    run_stage pytest_tests pytest_stage pytest_tests parallel "" tests
    # Workspace tooling tests. The powerline final-test manifest contract skips
    # itself when the sibling disturbance_nmpc dataset checkout is absent.
    run_stage pytest_scripts_workspace pytest_stage pytest_scripts_workspace parallel "" scripts/workspace
    run_stage pytest_cli pytest_stage pytest_cli parallel "${workspace_root}/tools/III-Drone-CLI" \
      tools/III-Drone-CLI/test
    run_stage pytest_scripts_ci pytest_stage pytest_scripts_ci serial "" scripts/ci
    run_stage pytest_mcp pytest_stage pytest_mcp serial "${workspace_root}/tools/III-Drone-MCP" \
      tools/III-Drone-MCP/test
  ) &

  (
    run_stage contracts_ts python3 src/III-Drone-Contracts/scripts/generate_typescript.py \
      --output src/III-Drone-GC/frontend/src/generated/contracts.ts --check
    frontend_stages
  ) &
  wait
  run_stage ros_timing timing_stage "${cmake_packages[@]}" "${timing_python_packages[@]}"
  run_stage pytest_timing pytest_timing_stage
else
  skip_stage tests "the build failed"
fi

wait
write_summary
grep -q '^PASS' "${report_dir}/summary.txt"
