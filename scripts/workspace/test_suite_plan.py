"""scripts/workspace/suite_plan.py: discovered packages, lanes, per-stage isolation."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("suite_plan", ROOT / "scripts/workspace/suite_plan.py")
plan = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(plan)

COLCON_LIST = "\n".join([
    "behaviortree_cpp\tsrc/BehaviorTree.CPP\t(ros.ament_cmake)",
    "example_mode_goto_cpp\tsrc/px4-ros2-interface-lib/examples/cpp/modes/goto\t(ros.ament_cmake)",
    "iii_drone_core\tsrc/III-Drone-Core\t(ros.ament_cmake)",
    "iii_drone_supervision\tsrc/III-Drone-Supervision\t(ros.ament_python)",
    "iii_drone_gc\tsrc/III-Drone-GC\t(ros.ament_python)",
    "magnetic_charger_gripper_sim\tsrc/magnetic-charger-gripper-ros2/magnetic_charger_gripper_sim\t(ros.ament_cmake)",
    "px4_msgs\tsrc/px4_msgs\t(ros.ament_cmake)",
    "iwr6843aop_pub\tsrc/iwr6843aop-ROS2-pkg\t(ros.ament_python)",
    "microxrcedds_agent\tsrc/Micro-XRCE-DDS-Agent\t(cmake)",
    "brand_new_pkg\tsrc/Some-New-III-Repo/brand_new_pkg\t(ros.ament_python)",
])


def test_every_package_outside_the_third_party_repositories_is_iii():
    names = [name for name, _p, _k in plan.owned(plan.colcon_list(COLCON_LIST))]
    assert names == ["brand_new_pkg", "iii_drone_core", "iii_drone_gc", "iii_drone_supervision",
                     "magnetic_charger_gripper_sim"]


def test_lanes_cover_every_package_once_and_list_the_cmake_ones():
    rows = plan.owned(plan.colcon_list(COLCON_LIST))
    lines = plan.lanes(rows, full=False)
    entries = lines[0].split()[1:] + lines[1].split()[1:]
    assert sorted(e.split(":")[0] for e in entries) == sorted(name for name, _p, _k in rows)
    assert lines[2].split()[1:] == ["iii_drone_core", "magnetic_charger_gripper_sim"]
    assert lines[3].startswith("timing-python")


def test_only_a_python_package_whose_conftest_handles_xdist_runs_parallel(tmp_path, monkeypatch):
    monkeypatch.setattr(plan, "WORKSPACE", tmp_path)
    (tmp_path / "src/A/test").mkdir(parents=True)
    (tmp_path / "src/A/test/conftest.py").write_text('if os.environ.get("PYTEST_XDIST_WORKER"): pass\n')
    (tmp_path / "src/B/test").mkdir(parents=True)
    (tmp_path / "src/B/test/conftest.py").write_text("# no domain handling\n")
    rows = [("a", "src/A", "ros.ament_python"), ("b", "src/B", "ros.ament_python"), ("c", "src/A", "ros.ament_cmake")]
    entries = " ".join(plan.lanes(rows, full=True)[:2])
    assert "a:parallel" in entries and "b:serial" in entries and "c:serial" in entries


def test_the_real_workspace_discovers_the_iii_packages():
    pytest.importorskip("colcon_core")
    try:
        names = [name for name, _p, _k in plan.owned(plan.colcon_list())]
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("colcon list unavailable")
    assert {"iii_drone_core", "iii_drone_supervision", "iii_drone_interfaces"} <= set(names)
    assert not any(name.startswith(("behaviortree", "px4_", "example_", "micro")) for name in names)


def test_isolate_holds_a_coordinated_domain_and_a_partition_of_its_own(monkeypatch):
    pytest.importorskip("domain_coordinator")
    probe = ("import json, os; print(json.dumps({k: os.environ.get(k) for k in "
             "('ROS_DOMAIN_ID', 'GZ_PARTITION', 'ROS_AUTOMATIC_DISCOVERY_RANGE')}))")
    monkeypatch.setenv("ROS_DOMAIN_ID", "64")
    outs = []
    for _ in range(2):
        out = subprocess.run([sys.executable, str(ROOT / "scripts/workspace/suite_plan.py"), "isolate", "unit",
                              "--", sys.executable, "-c", probe], capture_output=True, text=True, check=True).stdout
        outs.append(json.loads(out.strip().splitlines()[-1]))
    for env in outs:
        assert env["ROS_DOMAIN_ID"].isdigit() and env["ROS_DOMAIN_ID"] not in ("64", "42", "74")
        assert 1 <= int(env["ROS_DOMAIN_ID"]) <= 100
        assert env["ROS_AUTOMATIC_DISCOVERY_RANGE"] == "LOCALHOST"
        assert env["GZ_PARTITION"].startswith("iii-suite-unit-")
    assert outs[0]["GZ_PARTITION"] != outs[1]["GZ_PARTITION"]
