from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def test_aircraft_convergence_uses_no_receiver_or_firewall_role() -> None:
    playbook = _read("deployment/ansible/playbooks/aircraft-converge.yml")
    assert "hosts: all" in playbook
    assert "role: receiver" not in playbook
    assert "role: firewall" not in playbook
    assert "role: host_maintenance_install" not in playbook


def test_developer_identity_is_interactive_and_not_forced_command() -> None:
    identity = _read("deployment/ansible/roles/identity/tasks/main.yml")
    assert "password_lock: false" in identity
    assert "PermitRootLogin yes" in identity
    assert "AllowTcpForwarding yes" in identity
    assert "50-iii-forced-command.conf" in identity
    assert "name: iii-deploy" in identity
    assert "state: absent" in identity
    assert "iii_provisioning_inputs" not in identity


def test_runtime_units_launch_the_editable_workspace_without_sandboxing() -> None:
    for relative in (
        "deployment/systemd/iii-system-daemon.service",
        "deployment/systemd/iii-runtime-api.service",
    ):
        unit = _read(relative)
        assert "/home/iii/ws/install/setup.bash" in unit
        assert "/home/iii/ws/.venv/bin/python" in unit
        assert "iii-deployment-receiver" not in unit
        for directive in (
            "ProtectSystem",
            "ProtectHome",
            "NoNewPrivileges",
            "PrivateTmp",
            "ReadWritePaths",
            "RestrictSUIDSGID",
            "RestrictAddressFamilies",
        ):
            assert directive not in unit


def test_runtime_environment_does_not_require_credentials_or_immutable_release() -> None:
    environment = _read(
        "deployment/ansible/roles/runtime_control_plane/templates/runtime.env.j2"
    )
    assert "/home/iii/.config/iii_drone" in environment
    assert "REQUIRE_SECRETS" not in environment
    assert "CREDENTIALS_PATH" not in environment
    assert "/opt/iii" not in environment


def test_developer_filesystem_removes_immutable_release_surface() -> None:
    filesystem = _read("deployment/ansible/roles/filesystem/tasks/main.yml")
    assert "/home/iii/ws" in filesystem
    assert "/opt/iii" in filesystem
    assert 'rm -rf -- "$path"' in filesystem
    assert "iii-deploy" not in filesystem


def test_package_and_time_setup_use_ordinary_host_defaults() -> None:
    packages = _read("deployment/ansible/roles/apt_baseline/tasks/main.yml")
    variables = _read("deployment/ansible/vars/raspberry-pi-5-noble-arm64.yml")
    time = _read("deployment/ansible/roles/time/tasks/main.yml")
    assert "snapshot" not in packages.lower()
    assert "nftables" not in variables
    assert "ros-dev-tools" in variables
    assert "ros-jazzy-ros-base" in variables
    assert "ros-infrastructure/ros-apt-source" in packages
    assert "ros2-apt-source_" in packages
    assert "makestep" not in time


def test_usb_ethernet_is_owned_once_by_the_workstation_link() -> None:
    first_boot = _read("tools/III-Drone-CLI/iii/host.py")
    workstation = _read(
        "deployment/ansible/roles/network_baseline/templates/70-iii-workstation.yaml.j2"
    )
    px4_network = _read(
        "deployment/ansible/roles/network_baseline/templates/80-iii-px4.yaml.j2"
    )

    # The first boot and provisioning use one netplan ID, so provisioning's
    # file replaces cloud-init's; neither leases a second address by DHCP.
    assert "workstation-usb-ethernet" in first_boot
    assert "workstation-usb-ethernet" in workstation
    assert "dhcp4: false" in first_boot
    assert "dhcp4: true" not in first_boot
    assert "dhcp4: false" in workstation
    assert "workstation-ethernet" not in px4_network


def test_runtime_user_keeps_its_shared_memory_across_logouts() -> None:
    # Fast DDS shared-memory transport (the REAL profile's default) breaks when
    # logind removes the runtime user's POSIX shared memory after an SSH logout.
    tasks = _read("deployment/ansible/roles/runtime_control_plane/tasks/main.yml")
    handlers = _read("deployment/ansible/roles/runtime_control_plane/handlers/main.yml")
    assert "dest: /etc/systemd/logind.conf.d/50-iii-keep-ipc.conf" in tasks
    assert "RemoveIPC=no" in tasks
    assert "notify: Restart systemd-logind" in tasks
    assert "name: Restart systemd-logind" in handlers
    # Every profile: the real aircraft runs shared memory too.
    task = tasks.split("- name: Keep the runtime user's shared memory across logouts", 1)[1]
    task = task.split("\n- name:", 1)[0]
    assert "when:" not in task



def _runtime_environment(profile: str) -> dict[str, str]:
    jinja2 = __import__("pytest").importorskip("jinja2")
    yaml = __import__("pytest").importorskip("yaml")
    values = yaml.safe_load(_read("deployment/ansible/vars/raspberry-pi-5-noble-arm64.yml"))
    values["iii_profile"] = profile
    rendered = jinja2.Environment(undefined=jinja2.StrictUndefined).from_string(
        _read("deployment/ansible/roles/runtime_control_plane/templates/runtime.env.j2")
    ).render(values)
    return dict(
        line.split("=", 1) for line in rendered.splitlines() if line and not line.startswith("#")
    )


def test_px4_link_unit_runs_mavsdk_server_independently() -> None:
    unit = _read("deployment/systemd/iii-px4-link.service")
    assert "Restart=always" in unit
    assert "After=network-online.target" in unit
    assert "PartOf=iii.target" in unit
    assert "WantedBy=multi-user.target iii.target" in unit
    assert "EnvironmentFile=/etc/iii/runtime.env" in unit
    assert "/home/iii/ws/scripts/px4_link/run_px4_link.sh" in unit
    # Independent of the daemon and the Runtime API; they want it.
    assert "iii-system-daemon" not in unit and "iii-runtime-api" not in unit
    for relative in (
        "deployment/systemd/iii-system-daemon.service",
        "deployment/systemd/iii-runtime-api.service",
        "tools/systemd/iii-system-daemon.service",
        "tools/systemd/iii-runtime-api.service",
    ):
        wants = [line for line in _read(relative).splitlines() if line.startswith("Wants=")]
        assert any("iii-px4-link.service" in line for line in wants), relative
        assert "Requires=iii-px4-link" not in _read(relative)
    dev_unit = _read("tools/systemd/iii-px4-link.service")
    assert "Restart=always" in dev_unit
    assert "setup/paths.bash" in dev_unit


def test_provisioning_installs_and_enables_the_px4_link() -> None:
    tasks = _read("deployment/ansible/roles/runtime_control_plane/tasks/main.yml")
    assert tasks.count("- iii-px4-link.service") == 2  # installed and enabled
    assert "name: iii-px4-link.service" in tasks
    assert "iii_runtime_env_file is changed" in tasks
    assert "/etc/systemd/system/iii-px4-link.service" in _read(
        "deployment/ansible/roles/host_health/tasks/main.yml"
    )


def test_runtime_environment_carries_px4_link_and_flight_data_settings() -> None:
    expected = {"hil": "14544", "real": "14540", "opti_track": "14540"}
    for profile, port in expected.items():
        environment = _runtime_environment(profile)
        assert environment["III_PX4_LINK_ENDPOINT"] == f"udpin://0.0.0.0:{port}"
        assert environment["III_PX4_LINK_ENDPOINT"] == environment["III_RUNTIME_API_PX4_MAVLINK_ENDPOINT"]
        assert environment["III_PX4_LINK_GRPC_PORT"] == "50051"
        assert environment["III_FLIGHT_DATA_MAX_BYTES"] == "40000000000"
        assert environment["III_FLIGHT_DATA_MIN_FREE_BYTES"] == "15000000000"
        assert environment["III_FLIGHT_DATA_HARD_FLOOR_BYTES"] == "2000000000"
        # III keeps running after a flight; PX4 logs are downloaded on demand.
        assert "III_AUTO_STOP_AFTER_FLIGHT" not in environment, profile
        assert "III_PX4_LOG_DOWNLOAD_WHEN" not in environment, profile


def test_px4_link_launcher_and_dev_installer() -> None:
    import os
    import subprocess

    launcher = ROOT / "scripts/px4_link/run_px4_link.sh"
    assert os.access(launcher, os.X_OK)
    environment = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "III_PX4_LINK_SERVER": "/bin/true",
        "III_RUNTIME_API_PX4_MAVLINK_ENDPOINT": "udpin://0.0.0.0:14544",
    }
    result = subprocess.run(
        [str(launcher), "--print-command"], env=environment, capture_output=True, text=True, check=True
    )
    assert result.stdout.split() == [
        "/bin/true", "-p", "50051", "--sysid", "255", "--compid", "190", "udpin://0.0.0.0:14544"
    ]
    environment.update(III_PX4_LINK_ENDPOINT="udpin://0.0.0.0:14600", III_PX4_LINK_GRPC_PORT="50061")
    result = subprocess.run(
        [str(launcher), "--print-command"], env=environment, capture_output=True, text=True, check=True
    )
    assert result.stdout.split()[2] == "50061" and result.stdout.split()[-1] == "udpin://0.0.0.0:14600"

    installer = subprocess.run(
        [str(ROOT / "scripts/systemd/install_px4_link_service.sh"), "--dry-run"],
        capture_output=True, text=True, check=True,
    )
    assert "tools/systemd/iii-px4-link.service" in installer.stdout
    assert "systemctl enable iii-px4-link.service" in installer.stdout
    assert "./scripts/systemd/install_px4_link_service.sh" in _read(".devcontainer/post_start.sh")


def test_live_visualization_is_provisioned() -> None:
    """iii viz (docs/live-visualization.md): domain_bridge from apt and the
    visualization domain in runtime.env, distinct from the stack's."""
    yaml = __import__("pytest").importorskip("yaml")
    values = yaml.safe_load(_read("deployment/ansible/vars/raspberry-pi-5-noble-arm64.yml"))
    assert "ros-jazzy-domain-bridge" in values["iii_ros_packages"]
    assert values["iii_viz_ros_domain_id"] == 43 != values["iii_ros_domain_id"]
    for profile in ("hil", "real", "opti_track"):
        environment = _runtime_environment(profile)
        assert environment["III_VIZ_DOMAIN_ID"] == "43"
        assert environment["III_VIZ_DOMAIN_ID"] != environment["ROS_DOMAIN_ID"]
    preflight = _read("deployment/ansible/roles/preflight/tasks/main.yml")
    assert "(iii_viz_ros_domain_id | int) != (iii_ros_domain_id | int)" in preflight
    assert "(iii_viz_ros_domain_id | int) != 0" in preflight
    # A binary package: the ARM64 deployment builds nothing on the Pi for it.
    assert "domain_bridge" not in _read("scripts/build/cross_compile_arm64.sh")


def test_the_runtime_units_signal_only_their_main_process() -> None:
    """KillMode=mixed: the daemon stops its own children (no restarts or recoveries during its stop)."""
    for relative in (
        "deployment/systemd/iii-system-daemon.service",
        "deployment/systemd/iii-runtime-api.service",
        "deployment/systemd/iii-px4-link.service",
        "tools/systemd/iii-system-daemon.service",
        "tools/systemd/iii-runtime-api.service",
        "tools/systemd/iii-px4-link.service",
    ):
        unit = _read(relative)
        assert "KillMode=mixed" in unit and "KillMode=control-group" not in unit, relative
    for relative in ("deployment/systemd/iii-system-daemon.service", "tools/systemd/iii-system-daemon.service"):
        assert any(line.startswith("TimeoutStopSec=20") for line in _read(relative).splitlines()), relative
    # Provisioning and iii deploy dev both install them.
    tasks = _read("deployment/ansible/roles/runtime_control_plane/tasks/main.yml")
    deploy = _read("tools/III-Drone-CLI/iii/developer_deploy.py")
    for unit in ("iii-system-daemon.service", "iii-runtime-api.service", "iii-px4-link.service"):
        assert f"- {unit}" in tasks
        assert f"deployment/systemd/{unit}" in deploy


def test_chrony_takes_px4_gps_time_and_the_ground_computer() -> None:
    tasks = _read("deployment/ansible/roles/time/tasks/main.yml")
    template = _read("deployment/ansible/roles/time/templates/iii-time.conf.j2")
    variables = _read("deployment/ansible/vars/raspberry-pi-5-noble-arm64.yml")
    assert "dest: /etc/chrony/conf.d/iii-time.conf" in tasks and "notify: Restart chrony" in tasks
    refclock = [line for line in template.splitlines() if line.startswith("refclock ")]
    assert refclock == ["refclock SHM 2:perm=0666 refid PX4G poll 2 precision 1e-1 delay 0.2"]
    assert "server {{ iii_workstation_gateway }} iburst" in template
    assert "iii_workstation_gateway: 10.42.0.1" in variables
    # The daemon writes the unit the refclock reads.
    gps = _read("src/III-Drone-Supervision/iii_drone_supervision/flight_data/gps_time.py")
    assert "SHM_UNIT = 2" in gps and "refclock SHM 2:perm=0666" in gps
    # The ground computer serves that link (its installer).
    installer = _read("scripts/install_gc.py")
    assert 'AIRCRAFT_LINK_SUBNET = "10.42.0.0/24"' in installer and "local stratum 10 orphan" in installer
