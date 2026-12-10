#!/usr/bin/env python3
"""Package discovery, lanes and per-stage isolation for run_iii_test_suite.sh.

  suite_plan.py packages            the III-owned packages: every package `colcon list` finds under
                                    src/ except those of the forked and third-party submodules
                                    (CLAUDE.md 5.2 and 5.3) and example_*, one per line
  suite_plan.py lanes --fast|--full the two test lanes, one line each:
                                    "<lane> <package>:<parallel|serial> ...", balanced by the
                                    packages' measured durations (a new package counts 60 s), a
                                    line "cmake <package> ..." of the CMake packages and a line
                                    "timing-python <package> ..." of the Python packages with
                                    tests marked timing (both for the timing stage)
  suite_plan.py isolate NAME -- CMD run CMD in a ROS domain and a Gazebo partition of its own: the
                                    domain is taken through domain_coordinator and held while CMD
                                    runs, so no coordinated test (they skip the domain they inherit
                                    and every held one) and no other stage shares it

A package's pytest suite runs on pytest-xdist workers ("parallel") only when its test conftest
gives each worker a ROS domain of its own (it handles PYTEST_XDIST_WORKER); otherwise serially.
`colcon list` output can be given on stdin (tests).
"""
from __future__ import annotations

import argparse
import contextlib
import os
import subprocess
import sys
import uuid
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
THIRD_PARTY = {
    "BehaviorTree.CPP", "BehaviorTree.ROS2", "px4-ros2-interface-lib", "iwr6843aop-ROS2-pkg",
    "Micro-XRCE-DDS-Agent", "dynamic_message_introspection", "micro-ROS-Agent", "micro_ros_msgs", "px4_msgs",
}
# Seconds of `colcon test` per package in the FAST and FULL suites (workstation, 12 jobs).
DURATIONS = {
    "iii_drone_core": (85, 90), "iii_drone_configuration": (31, 33), "iii_drone_mission": (20, 20),
    "iii_drone_simulation": (28, 28), "iii_drone_interfaces": (1, 1), "iii_drone_supervision": (30, 120),
    "iii_drone_runtime": (12, 12), "iii_drone_contracts": (2, 2), "iii_drone_gc": (4, 4),
    "magnetic_charger_gripper": (95, 95), "magnetic_charger_gripper_sim": (85, 85),
    "magnetic_charger_gripper_interfaces": (2, 2),
}
NEW_PACKAGE_S = 60
PYTEST_SUITES_S = 70     # tests/, scripts/workspace, scripts/ci, CLI and MCP: the Python lane's own suites
LIVE_STACK_DOMAINS = {42, 74}


def colcon_list(stdin_text: str | None = None) -> list[tuple[str, str, str]]:
    text = stdin_text if stdin_text is not None else subprocess.run(
        ["colcon", "list", "--base-paths", "src"], cwd=WORKSPACE, capture_output=True, text=True, check=True).stdout
    rows = []
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3:
            rows.append((parts[0].strip(), parts[1].strip(), parts[2].strip().strip("()")))
    return rows


def owned(rows: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    result = []
    for name, path, kind in rows:
        parts = Path(path).parts
        if len(parts) < 2 or parts[0] != "src" or parts[1] in THIRD_PARTY or name.startswith("example_"):
            continue
        result.append((name, path, kind))
    return sorted(result)


def xdist_ready(path: str) -> bool:
    conftest = WORKSPACE / path / "test" / "conftest.py"
    return conftest.is_file() and "PYTEST_XDIST_WORKER" in conftest.read_text(errors="replace")


def lanes(rows: list[tuple[str, str, str]], full: bool) -> list[str]:
    """Greedy longest-first over two lanes; the Python lane also runs the pytest suites."""
    loads = {"cpp": 0.0, "python": float(PYTEST_SUITES_S)}
    members: dict[str, list[str]] = {"cpp": [], "python": []}
    estimate = {name: DURATIONS.get(name, (NEW_PACKAGE_S, NEW_PACKAGE_S))[1 if full else 0] for name, _p, _k in rows}
    for name, path, kind in sorted(rows, key=lambda r: -estimate[r[0]]):
        lane = min(loads, key=loads.get)
        loads[lane] += estimate[name]
        mode = "parallel" if kind == "ros.ament_python" and xdist_ready(path) else "serial"
        members[lane].append(f"{name}:{mode}")
    cmake = [name for name, _p, kind in rows if kind == "ros.ament_cmake"]
    timing_python = [name for name, path, kind in rows if kind == "ros.ament_python" and has_timing_tests(path)]
    return [f"cpp {' '.join(members['cpp'])}", f"python {' '.join(members['python'])}", f"cmake {' '.join(cmake)}",
            f"timing-python {' '.join(timing_python)}".rstrip()]


def has_timing_tests(path: str) -> bool:
    """A Python package with pytest tests marked timing (they run in the timing stage)."""
    test_dir = WORKSPACE / path / "test"
    return test_dir.is_dir() and any("mark.timing" in f.read_text(errors="replace") for f in test_dir.rglob("*.py"))


def isolate(name: str, command: list[str]) -> int:
    import domain_coordinator

    reserved = set(LIVE_STACK_DOMAINS)
    for var in ("ROS_DOMAIN_ID", "III_HIL_ROS_DOMAIN_ID", "III_DATASET_ROS_DOMAIN_ID"):
        value = os.environ.get(var, "").strip()
        if value.isdigit():
            reserved.add(int(value))
    candidates = iter([d for d in range(1, 101) if d not in reserved] * 2)
    with contextlib.ExitStack() as stack:
        domain = stack.enter_context(domain_coordinator.domain_id(lambda: next(candidates)))
        env = dict(os.environ, ROS_DOMAIN_ID=str(domain), ROS_AUTOMATIC_DISCOVERY_RANGE="LOCALHOST",
                   GZ_PARTITION=f"iii-suite-{name}-{uuid.uuid4().hex[:8]}")
        env.pop("III_ROS_TEST_DOMAIN_ISOLATED", None)
        env.pop("ROS_TEST_DOMAIN_ISOLATED", None)
        print(f"[suite_plan] {name}: ROS_DOMAIN_ID={domain} GZ_PARTITION={env['GZ_PARTITION']}", flush=True)
        return subprocess.run(command, env=env).returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("packages")
    lane_parser = sub.add_parser("lanes")
    mode = lane_parser.add_mutually_exclusive_group()
    mode.add_argument("--fast", action="store_true")
    mode.add_argument("--full", action="store_true")
    iso = sub.add_parser("isolate")
    iso.add_argument("name")
    iso.add_argument("cmd", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.command == "isolate":
        command = args.cmd[1:] if args.cmd[:1] == ["--"] else args.cmd
        return isolate(args.name, command)
    stdin_text = None if sys.stdin.isatty() else sys.stdin.read() or None
    rows = owned(colcon_list(stdin_text))
    if args.command == "packages":
        print("\n".join(name for name, _p, _k in rows))
    else:
        print("\n".join(lanes(rows, args.full)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
