"""Convergent re-provisioning skips package work the host provably has.

roles/apt_baseline reads the installed packages (dpkg) and the configured
package sources (apt index targets) once; each apt step runs only for what that
read shows missing, and `iii host provision --full` (iii_provision_full) forces
them. These tests run the real probe and the real `when:` conditions under
ansible-playbook against fake dpkg-query, apt-get and systemctl commands; no
package is installed and nothing outside the test directory is touched.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
ANSIBLE = ROOT / "deployment/ansible"
VARS = ANSIBLE / "vars/raspberry-pi-5-noble-arm64.yml"
ROLES = ANSIBLE / "roles"
APT_TASKS = yaml.safe_load((ROLES / "apt_baseline/tasks/main.yml").read_text(encoding="utf-8"))
SUITES = ("noble", "noble-updates", "noble-security", "noble-backports")

needs_ansible = pytest.mark.skipif(
    shutil.which("ansible-playbook") is None, reason="ansible-playbook is not installed"
)


def _all_packages() -> list[str]:
    values = yaml.safe_load(VARS.read_text(encoding="utf-8"))
    return sorted(
        set(values["iii_apt_bootstrap_packages"] + values["iii_host_packages"] + values["iii_ros_packages"]
            + values["iii_hardware_packages"] + values["iii_wifi_packages"] + ["ros2-apt-source"])
    )


def _when(task: dict) -> str:
    condition = task.get("when", True)
    conditions = condition if isinstance(condition, list) else [condition]
    return " and ".join(f"({str(item).strip()})" for item in conditions)


def _gated_tasks() -> dict[str, str]:
    """Every package task whose `when:` decides whether apt runs."""

    gated = {task["name"]: _when(task) for task in APT_TASKS if "when" in task}
    for role in ("hardware_baseline", "network_baseline"):
        for task in yaml.safe_load((ROLES / role / "tasks/main.yml").read_text(encoding="utf-8")):
            if "ansible.builtin.apt" in task:
                gated[task["name"]] = _when(task)
    return gated


def _fake_tools(directory: Path, *, installed: set[str], targets: list[str]) -> Path:
    """dpkg-query and apt-get that answer from the scenario, nothing else."""

    directory.mkdir(parents=True)
    (directory / "installed").write_text("\n".join(sorted(installed)) + "\n", encoding="utf-8")
    (directory / "targets").write_text("".join(f"{line}\n" for line in targets), encoding="utf-8")
    (directory / "dpkg-query").write_text(
        "#!/bin/sh\n"
        "status=1\n"
        "for argument in \"$@\"; do\n"
        "  case \"$argument\" in -W|-f=*) continue ;; esac\n"
        f"  if grep -qx \"$argument\" {directory}/installed; then printf 'ii |%s\\n' \"$argument\"; status=0;\n"
        # dpkg remembers a removed package with its configuration as "rc ".
        "  elif [ \"$argument\" = curl ]; then printf 'rc |%s\\n' \"$argument\";\n"
        "  else echo \"dpkg-query: no packages found matching $argument\" >&2; fi\n"
        "done\n"
        "exit $status\n",
        encoding="utf-8",
    )
    (directory / "apt-get").write_text(
        f"#!/bin/sh\n[ \"$1\" = indextargets ] || exit 100\ncat {directory}/targets\n", encoding="utf-8"
    )
    for name in ("dpkg-query", "apt-get"):
        (directory / name).chmod(0o755)
    return directory


def _decide(tmp_path: Path, *, installed: set[str], targets: list[str], ros_sources: bool,
            profile: str = "opti_track", full: bool = False) -> dict:
    tools = _fake_tools(tmp_path / "bin", installed=installed, targets=targets)
    sources = tmp_path / "ros2.sources"
    if ros_sources:
        sources.write_text("Types: deb\n", encoding="utf-8")
    verdict = tmp_path / "verdict.json"
    checks = {name: "{{ " + condition + " }}" for name, condition in _gated_tasks().items()}
    playbook = tmp_path / "decide.yml"
    playbook.write_text(
        yaml.safe_dump([
            {
                "hosts": "localhost",
                "connection": "local",
                "gather_facts": False,
                "vars_files": [str(VARS)],
                "environment": {"PATH": f"{tools}:{os.environ.get('PATH', '/usr/bin:/bin')}"},
                "tasks": [
                    {"ansible.builtin.include_role": {"name": "apt_baseline", "tasks_from": "probe"}},
                    {
                        "ansible.builtin.copy": {
                            "dest": str(verdict),
                            "content": "{{ {'runs': iii_checks, 'missing': iii_packages_missing,"
                                       " 'universe': iii_universe_enabled,"
                                       " 'ros_source': iii_ros_source_present} | to_json }}",
                        },
                        "vars": {"iii_checks": checks},
                    },
                ],
            }
        ]),
        encoding="utf-8",
    )
    completed = subprocess.run(
        ["ansible-playbook", "-i", "localhost,", str(playbook),
         "-e", f"iii_profile={profile}", "-e", f"iii_provision_full={str(full).lower()}",
         "-e", f"iii_ros_apt_sources_file={sources}"],
        env={**os.environ, "ANSIBLE_CONFIG": str(ANSIBLE / "ansible.cfg"),
             "ANSIBLE_ROLES_PATH": str(ROLES), "ANSIBLE_NOCOLOR": "1"},
        stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    result = json.loads(verdict.read_text(encoding="utf-8"))
    result["running"] = {name for name, runs in result["runs"].items() if runs in (True, "True")}
    return result


def _targets(*, universe_suites=SUITES) -> list[str]:
    lines = ["ROS|noble|main"]
    for suite in SUITES:
        lines += [f"Ubuntu|{suite}|main", f"Ubuntu|{suite}|restricted"]
        if suite in universe_suites:
            lines.append(f"Ubuntu|{suite}|universe")
    return lines


SOURCES = {
    "Enable the ordinary Ubuntu Universe repository",
    "Read the current official ROS package-source release",
    "Install the official ROS package-source configuration",
}
REFRESH = "Refresh Ubuntu and ROS package indexes"
INSTALL = "Install developer host and ROS packages"


@needs_ansible
def test_a_provisioned_host_skips_every_package_step(tmp_path):
    result = _decide(tmp_path, installed=set(_all_packages()), targets=_targets(), ros_sources=True)
    assert result["missing"] == [] and result["universe"] and result["ros_source"]
    assert result["running"] == set()


@needs_ansible
@pytest.mark.parametrize("profile", ["hil", "real", "opti_track"])
def test_a_profile_switch_alone_needs_no_package_work(tmp_path, profile):
    result = _decide(tmp_path, installed=set(_all_packages()), targets=_targets(), ros_sources=True,
                     profile=profile)
    assert result["running"] == set()


@needs_ansible
def test_full_forces_the_sources_the_refresh_and_every_install_check(tmp_path):
    result = _decide(tmp_path, installed=set(_all_packages()), targets=_targets(), ros_sources=True,
                     full=True)
    assert result["running"] == SOURCES | {
        REFRESH, INSTALL, "Install developer hardware utilities", "Install the Wi-Fi client tools",
    }


@needs_ansible
def test_a_missing_package_is_installed_after_a_refresh_without_touching_the_sources(tmp_path):
    installed = set(_all_packages()) - {"ros-jazzy-domain-bridge"}
    result = _decide(tmp_path, installed=installed, targets=_targets(), ros_sources=True)
    assert result["missing"] == ["ros-jazzy-domain-bridge"]
    assert result["running"] == {REFRESH, INSTALL}


@needs_ansible
def test_wifi_tools_are_required_only_for_a_wifi_profile(tmp_path):
    installed = set(_all_packages()) - {"iw"}
    assert _decide(tmp_path / "hil", installed=installed, targets=_targets(), ros_sources=True,
                   profile="hil")["running"] == set()
    result = _decide(tmp_path / "real", installed=installed, targets=_targets(), ros_sources=True,
                     profile="real")
    assert result["missing"] == ["iw"]
    assert result["running"] == {REFRESH, "Install the Wi-Fi client tools"}


@needs_ansible
def test_a_package_removed_with_its_configuration_counts_as_missing(tmp_path):
    # The fake dpkg reports curl as "rc " (removed, configuration kept).
    result = _decide(tmp_path, installed=set(_all_packages()) - {"curl"}, targets=_targets(),
                     ros_sources=True)
    assert "curl" in result["missing"]
    assert {"Install the package-source bootstrap tools", REFRESH, INSTALL} <= result["running"]


@needs_ansible
def test_universe_missing_from_one_suite_is_enabled_again(tmp_path):
    result = _decide(tmp_path, installed=set(_all_packages()),
                     targets=_targets(universe_suites=("noble", "noble-updates", "noble-backports")),
                     ros_sources=True)
    assert not result["universe"]
    assert result["running"] == {"Enable the ordinary Ubuntu Universe repository", REFRESH}


@needs_ansible
def test_a_missing_ros_source_file_installs_the_ros_source_again(tmp_path):
    result = _decide(tmp_path, installed=set(_all_packages()), targets=_targets(), ros_sources=False)
    assert not result["ros_source"]
    assert result["running"] == {
        "Read the current official ROS package-source release",
        "Install the official ROS package-source configuration",
        REFRESH,
    }


@needs_ansible
def test_a_fresh_host_runs_every_package_step(tmp_path):
    result = _decide(tmp_path, installed=set(), targets=[], ros_sources=False)
    assert not result["universe"] and not result["ros_source"]
    assert result["running"] == SOURCES | {
        "Install the package-source bootstrap tools", REFRESH, INSTALL,
        "Install developer hardware utilities", "Install the Wi-Fi client tools",
    }


def test_installed_packages_are_never_upgraded():
    for task in APT_TASKS:
        apt = task.get("ansible.builtin.apt") or {}
        assert apt.get("state", "present") == "present", task["name"]
        assert "upgrade" not in apt, task["name"]


def test_the_index_refresh_is_forced_after_a_source_change_or_on_full():
    refresh = next(task for task in APT_TASKS if task["name"] == REFRESH)["ansible.builtin.apt"]
    valid = " ".join(refresh["cache_valid_time"].split())
    assert valid.startswith("{{ 0 if (iii_provision_full | bool")
    assert "iii_universe_added is changed" in valid and "iii_ros_source_installed is changed" in valid
    universe = next(task for task in APT_TASKS if task["name"].startswith("Enable the ordinary Ubuntu"))
    # One refresh per run: add-apt-repository must not run its own apt update.
    assert "--no-update" in universe["ansible.builtin.command"]["cmd"]


def test_provisioning_defaults_to_the_convergent_run():
    assert yaml.safe_load(VARS.read_text(encoding="utf-8"))["iii_provision_full"] is False


def test_unit_states_are_read_in_one_round_trip(tmp_path):
    """update_policy and host_health read every update unit with one command."""

    fake = tmp_path / "systemctl"
    fake.write_text(
        "#!/bin/sh\n"
        "case \"$2\" in apt-daily.timer) echo enabled; exit 0 ;; nothing.service) echo not-found >&2; exit 1 ;; esac\n"
        "echo masked\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    for role in ("update_policy", "host_health"):
        tasks = yaml.safe_load((ROLES / role / "tasks/main.yml").read_text(encoding="utf-8"))
        read = next(task for task in tasks if task["name"] == "Read the automatic update units")
        assert "loop" not in read
        completed = subprocess.run(
            ["/bin/sh", "-c", read["ansible.builtin.shell"]],
            env={"PATH": f"{tmp_path}:/usr/bin:/bin", "III_UNITS": "apt-daily.timer nothing.service apt-daily.service"},
            capture_output=True, text=True, check=True,
        )
        assert completed.stdout.splitlines() == [
            "apt-daily.timer enabled", "nothing.service ", "apt-daily.service masked",
        ]


@needs_ansible
def test_one_task_removes_every_retired_control_plane_file(tmp_path):
    tasks = yaml.safe_load((ROLES / "runtime_control_plane/tasks/main.yml").read_text(encoding="utf-8"))
    remove = next(task for task in tasks if task["name"] == "Remove retired III units and overrides")
    assert remove["notify"] == "Reload systemd for III control plane"
    rendered = tmp_path / "paths.json"
    playbook = tmp_path / "paths.yml"
    playbook.write_text(yaml.safe_dump([{
        "hosts": "localhost", "connection": "local", "gather_facts": False,
        "tasks": [{"ansible.builtin.copy": {"dest": str(rendered),
                                            "content": "{{ iii_retired_control_plane_paths | to_json }}"},
                   "vars": remove["vars"]}],
    }]), encoding="utf-8")
    completed = subprocess.run(
        ["ansible-playbook", "-i", "localhost,", str(playbook)],
        env={**os.environ, "ANSIBLE_CONFIG": str(ANSIBLE / "ansible.cfg"), "ANSIBLE_NOCOLOR": "1"},
        stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    overrides = [
        f"/etc/systemd/system/{unit}.service.d/{name}"
        for unit in ("iii-system-daemon", "iii-runtime-api")
        for name in ("20-hil-split-domain.conf", "21-hil-cyclone-peer.conf", "40-shm-trial.conf", "30-hil-fastdds.conf")
    ]
    units = [
        "iii-deployment-receiver.service", "iii-deployment-receiver-candidate.service",
        "iii-deployment-receiver-reconcile.service", "iii-receiver-bootstrap-apply.service",
        "iii-receiver-bootstrap-apply.timer", "iii-receiver-bootstrap-prepare.service",
        "iii-receiver-bootstrap-reconcile.service", "iii-host-maintenance@.service",
        "iii-network-apply@.service", "iii-network-revert@.service", "iii-network-revert@.timer",
        "iii-network-timeout@.service",
    ]
    assert sorted(json.loads(rendered.read_text(encoding="utf-8"))) == sorted(
        overrides + ["/etc/iii/shm-trial.env"] + [f"/etc/systemd/system/{unit}" for unit in units]
    )
    # The current units and overrides are never in the list.
    assert not any(path.endswith(("30-iii-fastdds.conf", "iii-system-daemon.service", "iii.target"))
                   for path in json.loads(rendered.read_text(encoding="utf-8")))
