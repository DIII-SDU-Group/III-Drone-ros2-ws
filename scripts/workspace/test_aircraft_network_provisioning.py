"""Aircraft network provisioning (deployment/ansible roles/network_baseline).

The workstation USB Ethernet link has exactly one IPv4 address and its own
mDNS name, iii-wired.local, published on that link only. The optional Wi-Fi
client must not disturb the PX4 Ethernet link or the workstation link, must own
the default route while associated, and must never log or commit its secret.
A network change that could cut the provisioning session is applied after it.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import jinja2
import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
ANSIBLE = ROOT / "deployment/ansible"
VARS = ANSIBLE / "vars/raspberry-pi-5-noble-arm64.yml"
NETWORK_ROLE = ANSIBLE / "roles/network_baseline"
WIFI_TEMPLATE = NETWORK_ROLE / "templates/85-iii-wifi.yaml.j2"
PX4_TEMPLATE = NETWORK_ROLE / "templates/80-iii-px4.yaml.j2"
WORKSTATION_TEMPLATE = NETWORK_ROLE / "templates/70-iii-workstation.yaml.j2"
MDNS_UNIT_TEMPLATE = NETWORK_ROLE / "templates/iii-wired-mdns.service.j2"
MDNS_PROGRAM = NETWORK_ROLE / "files/iii-wired-mdns.py"
# Test-only values; never a real network's secret.
SSID = 'Lab "5G": #1 \\ Øst'
PASSPHRASE = 'not-a-real "secret" #: \\ value'


def _render(template: Path, **overrides) -> str:
    """Render like Ansible's template module (trim_blocks, to_json)."""

    values = yaml.safe_load(VARS.read_text(encoding="utf-8"))
    values.update(yaml.safe_load((NETWORK_ROLE / "defaults/main.yml").read_text(encoding="utf-8")))
    values.update(overrides)
    environment = jinja2.Environment(
        undefined=jinja2.StrictUndefined, trim_blocks=True, keep_trailing_newline=True
    )
    environment.filters["to_json"] = json.dumps
    environment.filters["quote"] = shlex.quote
    environment.filters["bool"] = lambda value: (
        value if isinstance(value, bool) else str(value).lower() in {"1", "true", "yes", "on"}
    )
    return environment.from_string(template.read_text(encoding="utf-8")).render(values)


def _wifi(**overrides) -> dict:
    values = {"iii_wifi_ssid": SSID, "iii_wifi_psk": PASSPHRASE, **overrides}
    return yaml.safe_load(_render(WIFI_TEMPLATE, **values))


def _tasks() -> list[dict]:
    return yaml.safe_load((NETWORK_ROLE / "tasks/main.yml").read_text(encoding="utf-8"))


def test_wifi_client_is_optional_and_carries_no_committed_secret():
    values = yaml.safe_load(VARS.read_text(encoding="utf-8"))
    assert values["iii_wifi_ssid"] == ""
    assert values["iii_wifi_psk"] == ""
    assert values["iii_wifi_remove"] is False
    assert values["iii_wifi_hidden"] is False
    # Every task that mentions the secret, or copies a file holding it,
    # refuses to log it.
    for task in _tasks():
        text = yaml.safe_dump(task)
        if "iii_wifi_psk" in text or "85-iii-wifi.yaml" in text and "state: absent" not in text:
            assert task.get("no_log") is True, task["name"]


def test_wifi_client_round_trips_ssid_and_passphrase_safely():
    network = _wifi()["network"]
    assert network["version"] == 2
    # Only the Wi-Fi interface is described: the PX4 and USB-Ethernet links
    # keep their own netplan files.
    assert set(network) == {"version", "wifis"}
    wlan = network["wifis"]["wlan0"]
    assert wlan["access-points"] == {SSID: {"password": PASSPHRASE}}
    assert wlan["dhcp4"] is True
    # Never delays boot or network-online.target when the lab is out of range.
    assert wlan["optional"] is True
    assert "regulatory-domain" not in wlan


def test_wifi_owns_the_default_route_over_wired_dhcp():
    wlan = _wifi()["network"]["wifis"]["wlan0"]
    # netplan's networkd backend gives wired DHCP routes metric 100.
    assert 0 < wlan["dhcp4-overrides"]["route-metric"] < 100


def test_wifi_regulatory_domain_is_rendered_only_when_selected():
    wlan = _wifi(iii_wifi_regulatory_domain="DK")["network"]["wifis"]["wlan0"]
    assert wlan["regulatory-domain"] == "DK"


def test_hidden_wifi_network_is_probed_by_name_only_when_selected():
    # A network that does not broadcast its SSID (the OptiTrack lab) is never
    # found by a passive scan; netplan's hidden flag makes the Pi probe for it.
    access_point = _wifi(iii_wifi_hidden=True)["network"]["wifis"]["wlan0"]["access-points"][SSID]
    assert access_point == {"password": PASSPHRASE, "hidden": True}
    assert "hidden" not in _wifi()["network"]["wifis"]["wlan0"]["access-points"][SSID]


def test_wifi_client_file_is_root_only_and_applied_through_netplan():
    tasks = {task["name"]: task for task in _tasks()}
    install = tasks["Install the active Wi-Fi client"]
    template = install["ansible.builtin.template"]
    assert template["dest"] == "/etc/netplan/85-iii-wifi.yaml"
    assert template["mode"] == "0600"
    assert install["no_log"] is True
    assert install["notify"] == "Apply III netplan"
    remove = tasks["Remove the active Wi-Fi client"]
    assert remove["ansible.builtin.file"] == {"path": "/etc/netplan/85-iii-wifi.yaml", "state": "absent"}
    assert remove["when"] == "iii_wifi_remove | bool"
    handlers = yaml.safe_load((NETWORK_ROLE / "handlers/main.yml").read_text(encoding="utf-8"))
    apply = next(handler for handler in handlers if handler.get("listen") == "Apply III netplan")
    assert apply["ansible.builtin.command"]["argv"] == ["/usr/sbin/netplan", "apply"]


def test_real_and_opti_track_each_keep_a_required_wifi_slot():
    values = yaml.safe_load(VARS.read_text(encoding="utf-8"))
    assert values["iii_wifi_slot_profiles"] == ["real", "opti_track"]
    slot = "{{ iii_wifi_slot_directory }}/{{ iii_profile }}.yaml"
    in_slot_profile = "iii_profile in iii_wifi_slot_profiles"
    tasks = {task["name"]: task for task in _tasks()}

    store = tasks["Store the Wi-Fi client in this profile's slot"]
    assert store["ansible.builtin.template"]["dest"] == slot
    assert store["ansible.builtin.template"]["mode"] == "0600"
    assert store["when"] == [in_slot_profile, "(iii_wifi_ssid | length) > 0"]

    # A profile without a stored client and without --wifi-ssid is refused.
    require = tasks["Require a Wi-Fi client for this profile"]
    assert require["ansible.builtin.assert"]["that"] == ["iii_wifi_slot.stat.exists"]
    assert in_slot_profile in require["when"]

    # Provisioning a slot profile always activates that profile's own client.
    activate = tasks["Activate this profile's Wi-Fi client"]
    assert activate["ansible.builtin.copy"]["src"] == slot
    assert activate["ansible.builtin.copy"]["dest"] == "/etc/netplan/85-iii-wifi.yaml"
    assert activate["ansible.builtin.copy"]["mode"] == "0600"
    assert activate["notify"] == "Apply III netplan"
    assert in_slot_profile in activate["when"]

    # hil sets the active client directly and may remove it; slot profiles may not.
    assert tasks["Install the active Wi-Fi client"]["when"][0] == "iii_profile not in iii_wifi_slot_profiles"
    validate = tasks["Validate the Wi-Fi client request"]["ansible.builtin.assert"]["that"]
    assert "not (iii_wifi_remove | bool) or iii_profile not in iii_wifi_slot_profiles" in validate

    names = list(tasks)
    assert names.index("Store the Wi-Fi client in this profile's slot") < names.index(
        "Require a Wi-Fi client for this profile"
    ) < names.index("Activate this profile's Wi-Fi client")


def test_opti_track_keeps_its_rigid_body_id_in_a_host_environment_file():
    """The pose relay's rigid body is a host setting (/etc/iii/opti_track.env),
    given once and required for opti_track before anything changes."""
    values = yaml.safe_load(VARS.read_text(encoding="utf-8"))
    assert values["iii_opti_track_env_file"] == "/etc/iii/opti_track.env"
    assert values["iii_opti_track_rigid_body_id"] == ""
    given = "(iii_opti_track_rigid_body_id | default('') | string | length) > 0"
    missing = "(iii_opti_track_rigid_body_id | default('') | string | length) == 0"

    preflight = {
        task["name"]: task
        for task in yaml.safe_load((ANSIBLE / "roles/preflight/tasks/main.yml").read_text(encoding="utf-8"))
    }
    read = preflight["Read the stored OptiTrack rigid-body ID"]
    assert read["ansible.builtin.command"]["argv"][-1] == "{{ iii_opti_track_env_file }}"
    assert read["check_mode"] is False and read["changed_when"] is False
    assert read["when"] == ["iii_profile == 'opti_track'", missing]
    require = preflight["Require the OptiTrack rigid-body ID for opti_track"]
    assert require["ansible.builtin.assert"]["that"] == ["iii_opti_track_rigid_body_stored.rc == 0"]
    assert require["when"] == ["iii_profile == 'opti_track'", missing]
    assert "--opti-track-rigid-body-id" in require["ansible.builtin.assert"]["fail_msg"]

    tasks = {
        task["name"]: task
        for task in yaml.safe_load(
            (ANSIBLE / "roles/runtime_control_plane/tasks/main.yml").read_text(encoding="utf-8")
        )
    }
    store = tasks["Store the OptiTrack rigid-body ID"]["ansible.builtin.lineinfile"]
    assert store["path"] == "{{ iii_opti_track_env_file }}"
    assert store["regexp"] == "^III_OPTI_TRACK_RIGID_BODY_ID="
    assert store["line"] == "III_OPTI_TRACK_RIGID_BODY_ID={{ iii_opti_track_rigid_body_id }}"
    assert store["create"] is True and store["mode"] == "0644"
    assert tasks["Store the OptiTrack rigid-body ID"]["when"] == given

    # The daemon (and so the relay, a boot-level entity) and the Runtime API read it.
    for unit in ("iii-system-daemon.service", "iii-runtime-api.service"):
        text = (ANSIBLE.parent / "systemd" / unit).read_text(encoding="utf-8")
        lines = text.splitlines()
        assert lines.index("EnvironmentFile=-/etc/iii/opti_track.env") > lines.index(
            "EnvironmentFile=/etc/iii/runtime.env"
        )


def test_provisioning_ends_by_restarting_the_daemon_and_the_runtime_api():
    tasks = yaml.safe_load(
        (ANSIBLE / "roles/runtime_control_plane/tasks/main.yml").read_text(encoding="utf-8")
    )
    restart = tasks[-1]
    assert restart["ansible.builtin.systemd_service"]["state"] == "restarted"
    assert restart["loop"] == ["iii-system-daemon.service", "iii-runtime-api.service"]


@pytest.mark.skipif(shutil.which("netplan") is None, reason="netplan is not installed")
def test_netplan_generates_a_wifi_client_beside_the_existing_links(tmp_path):
    netplan = tmp_path / "etc/netplan"
    netplan.mkdir(parents=True)
    (netplan / "80-iii-px4.yaml").write_text(_render(PX4_TEMPLATE), encoding="utf-8")
    (netplan / "70-iii-workstation.yaml").write_text(_render(WORKSTATION_TEMPLATE), encoding="utf-8")
    (netplan / "85-iii-wifi.yaml").write_text(
        _render(
            WIFI_TEMPLATE,
            iii_wifi_ssid=SSID,
            iii_wifi_psk=PASSPHRASE,
            iii_wifi_regulatory_domain="DK",
        ),
        encoding="utf-8",
    )
    for path in netplan.iterdir():
        path.chmod(0o600)
    completed = subprocess.run(
        ["netplan", "generate", "--root-dir", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    networkd = tmp_path / "run/systemd/network"
    wifi = (networkd / "10-netplan-wlan0.network").read_text(encoding="utf-8")
    assert "Name=wlan0" in wifi
    # An optional link never delays network-online.target: netplan < 1.1 marks
    # it RequiredForOnline=no, netplan >= 1.1 leaves it out of the wait-online
    # drop-in that lists the required links.
    wait_online = tmp_path / "run/systemd/system/systemd-networkd-wait-online.service.d/10-netplan.conf"
    assert "RequiredForOnline=no" in wifi or (
        wait_online.is_file() and "wlan0" not in wait_online.read_text(encoding="utf-8")
    )
    assert "RouteMetric=50" in wifi
    usb = (networkd / "10-netplan-workstation-usb-ethernet.network").read_text(encoding="utf-8")
    assert "Name=enx*" in usb
    # Exactly one address: static, no DHCP client.
    assert [line for line in usb.splitlines() if line.startswith("Address=")] == ["Address=10.42.0.15/24"]
    assert "DHCP=ipv4" not in usb and "DHCP=yes" not in usb
    assert "Gateway=10.42.0.1" in usb
    assert "Metric=100" in usb
    assert "DNS=10.42.0.1" in usb
    px4 = (networkd / "10-netplan-px4-ethernet.network").read_text(encoding="utf-8")
    assert "Address=10.41.10.1/24" in px4
    assert "DHCP" not in px4
    supplicant = tmp_path / "run/netplan/wpa-wlan0.conf"
    assert supplicant.is_file()
    assert "country=DK" in supplicant.read_text(encoding="utf-8")


PLAYBOOKS = ("aircraft-converge.yml", "aircraft-converge-target-equivalent.yml")


def _handlers() -> list[dict]:
    return yaml.safe_load((NETWORK_ROLE / "handlers/main.yml").read_text(encoding="utf-8"))


def test_wifi_switch_is_deferred_when_provisioning_arrived_over_the_wifi():
    """Switching the Wi-Fi client mid-play over that Wi-Fi cut the provisioning
    SSH session (2026-12-03): the remaining restarts never ran."""
    tasks = {task["name"]: task for task in _tasks()}
    names = list(tasks)
    registered = {
        "Activate this profile's Wi-Fi client": "iii_wifi_activated",
        "Install the active Wi-Fi client": "iii_wifi_installed",
        "Remove the active Wi-Fi client": "iii_wifi_removed",
    }
    changed = tasks["Note whether the active Wi-Fi client changed"]["ansible.builtin.set_fact"][
        "iii_wifi_client_changed"
    ]
    for name, variable in registered.items():
        assert tasks[name]["register"] == variable
        assert f"{variable} is changed" in changed
    # A switch deferred by a run that failed before scheduling it is redone.
    assert "iii_netplan_pending.stat.exists" in changed

    # The session's own address (SSH_CONNECTION, dropped by sudo) names the
    # interface it arrived on; it is read only when the Wi-Fi client changed.
    detect = tasks["Find the interface this provisioning session arrived on"]
    assert detect["become"] is False
    assert detect["check_mode"] is False
    assert detect["changed_when"] is False
    assert detect["when"] == "iii_wifi_client_changed | bool"
    script = detect["ansible.builtin.shell"]
    assert "SSH_CONNECTION" in script and "ip -o addr show to" in script
    assert "${address##*%}" in script  # link-local IPv6 names its interface

    # An undetermined interface counts as the Wi-Fi.
    defer = tasks["Defer the network switch when it would cut this session"]["ansible.builtin.set_fact"]
    assert "iii_wifi_client_changed | bool" in defer["iii_netplan_deferred_wifi"]
    assert "in ['', iii_wifi_interface]" in defer["iii_netplan_deferred_wifi"]
    deferred = tasks["Note whether the network switch is deferred"]["ansible.builtin.set_fact"][
        "iii_netplan_deferred"
    ]
    assert "iii_netplan_deferred_wifi | bool" in deferred
    assert "iii_netplan_deferred_workstation | bool" in deferred

    record = tasks["Record the deferred network switch"]
    assert record["ansible.builtin.file"]["path"] == "{{ iii_netplan_pending_marker }}"
    assert record["ansible.builtin.file"]["state"] == "touch"
    assert "iii_netplan_deferred | bool" in record["when"]
    # A switch left pending by an earlier run is deferred again (it counts as
    # a workstation link change), never applied under this session.
    assert "Apply a network switch left pending by an earlier run" not in tasks

    assert max(names.index(name) for name in registered) < names.index(
        "Note whether the active Wi-Fi client changed"
    ) < names.index("Find the interface this provisioning session arrived on") < names.index(
        "Defer the network switch when it would cut this session"
    ) < names.index("Note whether the network switch is deferred") < names.index(
        "Record the deferred network switch"
    )
    defaults = yaml.safe_load((NETWORK_ROLE / "defaults/main.yml").read_text(encoding="utf-8"))
    assert defaults["iii_netplan_pending_marker"].startswith("/run/")
    assert defaults["iii_netplan_deferred_delay_seconds"] == 15


def test_netplan_handler_is_skipped_while_the_switch_is_deferred():
    apply = next(handler for handler in _handlers() if handler.get("listen") == "Apply III netplan")
    # One handler serves the PX4 Ethernet link and the Wi-Fi client: netplan
    # applies every file at once, so a PX4 Ethernet change waits with it.
    assert apply["name"] == "Apply host-owned PX4 Ethernet"
    assert apply["when"] == [
        "not ansible_check_mode",
        "not (iii_netplan_deferred | default(false) | bool)",
    ]
    install_px4 = next(task for task in _tasks() if task["name"] == "Install the direct PX4 Ethernet link")
    assert install_px4["notify"] == "Apply host-owned PX4 Ethernet"


@pytest.mark.parametrize("playbook", PLAYBOOKS)
def test_deferred_wifi_switch_is_scheduled_last_and_outlives_the_session(playbook):
    play = yaml.safe_load((ANSIBLE / "playbooks" / playbook).read_text(encoding="utf-8"))[0]
    roles = [entry["role"] for entry in play["roles"]]
    # After the daemon/Runtime API restarts (runtime_control_plane) and host_health.
    assert roles[-2:] == ["runtime_control_plane", "host_health"]
    (switch,) = play["post_tasks"]
    assert switch["tags"] == ["always"]
    assert switch["when"] == ["iii_netplan_deferred | default(false) | bool", "not ansible_check_mode"]
    schedule, report = switch["block"]
    argv = schedule["ansible.builtin.command"]["argv"]
    assert argv[0] == "/usr/bin/systemd-run"
    assert argv[1].startswith("--unit=iii-network-switch-")
    assert "--collect" in argv
    assert "--on-active={{ iii_netplan_deferred_delay_seconds }}s" in argv
    assert "--timer-property=AccuracySec=1s" in argv
    assert argv[-1] == "/usr/sbin/netplan apply && rm -f {{ iii_netplan_pending_marker }}"
    # `iii host provision` reads this line (tools/III-Drone-CLI iii/host.py).
    assert report["ansible.builtin.debug"]["msg"] == (
        "III_NETWORK_SWITCH_DEFERRED delay_seconds={{ iii_netplan_deferred_delay_seconds }} "
        "wifi={{ iii_netplan_deferred_wifi | default(false) | bool | lower }} "
        "workstation={{ iii_netplan_deferred_workstation | default(false) | bool | lower }}"
    )


def test_both_provisioning_playbooks_end_identically():
    plays = [
        yaml.safe_load((ANSIBLE / "playbooks" / playbook).read_text(encoding="utf-8"))[0]
        for playbook in PLAYBOOKS
    ]
    assert plays[0]["roles"] == plays[1]["roles"]
    assert plays[0]["post_tasks"] == plays[1]["post_tasks"]


@pytest.mark.skipif(shutil.which("ansible-playbook") is None, reason="ansible-playbook is not installed")
@pytest.mark.parametrize("playbook", PLAYBOOKS)
def test_aircraft_playbook_passes_ansible_syntax_check(playbook):
    completed = subprocess.run(
        [
            "ansible-playbook",
            "--syntax-check",
            "-i",
            "localhost,",
            str(ANSIBLE / "playbooks" / playbook),
            "-e",
            "iii_profile=opti_track",
        ],
        cwd=ANSIBLE,
        env={"ANSIBLE_CONFIG": str(ANSIBLE / "ansible.cfg"), "PATH": "/usr/local/bin:/usr/bin:/bin:" + str(Path(shutil.which("ansible-playbook")).parent), "HOME": str(Path.home())},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


# --- Workstation USB Ethernet link: one address -----------------------------


def _workstation() -> dict:
    return yaml.safe_load(_render(WORKSTATION_TEMPLATE))["network"]


def test_workstation_link_has_exactly_one_static_address():
    """Static 10.42.0.15 plus DHCP gave the Pi two addresses on one cable
    (2026-12-09): the ground computer's shared connection leased it a second."""
    network = _workstation()
    assert set(network) == {"version", "ethernets"}
    link = network["ethernets"]["workstation-usb-ethernet"]
    # Any USB Ethernet adapter (Ubuntu names them enx<MAC>), never one MAC.
    assert link["match"] == {"name": "enx*"}
    assert link["addresses"] == ["10.42.0.15/24"]
    assert link["dhcp4"] is False
    assert "dhcp6" not in link
    assert link["link-local"] == []
    assert link["optional"] is True
    # The ground computer's shared connection stays route (behind Wi-Fi) and DNS.
    (route,) = link["routes"]
    assert route == {"to": "default", "via": "10.42.0.1", "metric": 100}
    assert _wifi()["network"]["wifis"]["wlan0"]["dhcp4-overrides"]["route-metric"] < route["metric"]
    assert link["nameservers"] == {"addresses": ["10.42.0.1"]}


def test_workstation_link_without_a_gateway_has_no_route():
    link = yaml.safe_load(_render(WORKSTATION_TEMPLATE, iii_workstation_gateway=""))["network"][
        "ethernets"
    ]["workstation-usb-ethernet"]
    assert "routes" not in link and "nameservers" not in link
    assert link["addresses"] == ["10.42.0.15/24"]


def test_first_boot_seed_and_provisioning_configure_the_same_link():
    sys.path.insert(0, str(ROOT / "tools/III-Drone-CLI"))
    try:
        from iii.host import _developer_first_boot_network
    finally:
        sys.path.pop(0)
    first_boot = yaml.safe_load(_developer_first_boot_network())
    # Same netplan ID, so provisioning's file replaces cloud-init's link.
    assert first_boot == _workstation()


def test_provisioning_takes_the_workstation_link_over_from_cloud_init():
    tasks = {task["name"]: task for task in _tasks()}
    names = list(tasks)
    install = tasks["Install the workstation USB Ethernet link"]
    assert install["ansible.builtin.template"]["dest"] == "/etc/netplan/70-iii-workstation.yaml"
    assert install["ansible.builtin.template"]["mode"] == "0600"
    assert install["register"] == "iii_workstation_link_installed"
    assert install["notify"] == "Apply III netplan"

    disable = tasks["Keep cloud-init from configuring the network again"]["ansible.builtin.copy"]
    assert disable["dest"] == "/etc/cloud/cloud.cfg.d/99-iii-disable-network-config.cfg"
    config = yaml.safe_load((NETWORK_ROLE / "files" / disable["src"]).read_text(encoding="utf-8"))
    assert config == {"network": {"config": "disabled"}}

    keep = tasks["Keep a copy of cloud-init's first-boot netplan file"]
    assert keep["ansible.builtin.copy"]["remote_src"] is True
    assert keep["ansible.builtin.copy"]["mode"] == "0600"
    assert keep["no_log"] is True
    retire = tasks["Retire cloud-init's first-boot netplan file"]
    assert retire["ansible.builtin.file"] == {"path": "{{ iii_cloud_init_netplan }}", "state": "absent"}
    assert retire["register"] == "iii_cloud_init_netplan_retired"
    assert retire["notify"] == "Apply III netplan"
    defaults = yaml.safe_load((NETWORK_ROLE / "defaults/main.yml").read_text(encoding="utf-8"))
    assert defaults["iii_cloud_init_netplan"] == "/etc/netplan/50-cloud-init.yaml"
    assert defaults["iii_retired_netplan_directory"].startswith("/etc/iii/")

    # The new file is in place before the old one goes; nothing applies until
    # the handler (or the deferred switch) runs.
    assert names.index("Install the workstation USB Ethernet link") < names.index(
        "Keep a copy of cloud-init's first-boot netplan file"
    ) < names.index("Retire cloud-init's first-boot netplan file")


def test_a_workstation_link_change_is_always_deferred_after_the_session():
    """Provisioning needs an Ethernet session, which is this link, and the
    session may run over the DHCP address the change removes."""
    tasks = {task["name"]: task for task in _tasks()}
    changed = tasks["Note whether the workstation USB Ethernet link changed"]["ansible.builtin.set_fact"][
        "iii_workstation_link_changed"
    ]
    assert "iii_workstation_link_installed is changed" in changed
    assert "iii_cloud_init_netplan_retired is changed" in changed
    assert "iii_netplan_pending.stat.exists" in changed
    defer = tasks["Defer the network switch when it would cut this session"]["ansible.builtin.set_fact"]
    assert defer["iii_netplan_deferred_workstation"] == "{{ iii_workstation_link_changed | bool }}"


@pytest.mark.skipif(shutil.which("netplan") is None, reason="netplan is not installed")
def test_netplan_merges_no_leftover_dhcp_once_cloud_init_is_retired(tmp_path):
    netplan = tmp_path / "etc/netplan"
    netplan.mkdir(parents=True)
    (netplan / "70-iii-workstation.yaml").write_text(_render(WORKSTATION_TEMPLATE), encoding="utf-8")
    (netplan / "70-iii-workstation.yaml").chmod(0o600)
    completed = subprocess.run(
        ["netplan", "get", "--root-dir", str(tmp_path), "ethernets.workstation-usb-ethernet"],
        capture_output=True, text=True, check=False,
    )
    assert completed.returncode == 0, completed.stderr
    link = yaml.safe_load(completed.stdout)
    assert link["addresses"] == ["10.42.0.15/24"]
    assert link.get("dhcp4") in (False, None)


# --- iii-wired.local: published on the workstation link only ----------------


def _program():
    spec = importlib.util.spec_from_file_location("iii_wired_mdns", MDNS_PROGRAM)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# `ip -j -4 address show` on the Pi, 2026-12-09 (static plus DHCP lease).
_IP_JSON = json.dumps([
    {"ifindex": 1, "ifname": "lo", "flags": ["LOOPBACK", "UP", "LOWER_UP"], "operstate": "UNKNOWN",
     "addr_info": [{"family": "inet", "local": "127.0.0.1", "prefixlen": 8, "scope": "host"}]},
    {"ifindex": 2, "ifname": "eth0", "flags": ["BROADCAST", "MULTICAST", "UP", "LOWER_UP"],
     "operstate": "UP",
     "addr_info": [{"family": "inet", "local": "10.41.10.1", "prefixlen": 24, "scope": "global"}]},
    {"ifindex": 3, "ifname": "enx806d97376322", "flags": ["BROADCAST", "MULTICAST", "UP", "LOWER_UP"],
     "operstate": "UP",
     "addr_info": [
         {"family": "inet", "local": "10.42.0.15", "prefixlen": 24, "scope": "global"},
         {"family": "inet", "local": "10.42.0.51", "prefixlen": 24, "scope": "global",
          "secondary": True, "dynamic": True},
     ]},
    {"ifindex": 4, "ifname": "wlan0", "flags": ["NO-CARRIER", "BROADCAST", "MULTICAST", "UP"],
     "operstate": "DOWN", "addr_info": []},
])


def test_publisher_follows_only_the_workstation_links_addresses():
    program = _program()
    assert program.wired_records("enx*", _IP_JSON) == {
        3: ("enx806d97376322", ("10.42.0.15", "10.42.0.51"))
    }
    one = json.loads(_IP_JSON)
    one[2]["addr_info"] = one[2]["addr_info"][:1]
    assert program.wired_records("enx*", json.dumps(one)) == {3: ("enx806d97376322", ("10.42.0.15",))}
    # No record while the link is down, has no carrier or no IPv4 address.
    down = json.loads(_IP_JSON)
    down[2]["operstate"] = "DOWN"
    down[2]["flags"] = ["NO-CARRIER", "BROADCAST", "MULTICAST", "UP"]
    assert program.wired_records("enx*", json.dumps(down)) == {}
    bare = json.loads(_IP_JSON)
    bare[2]["addr_info"] = []
    assert program.wired_records("enx*", json.dumps(bare)) == {}
    assert program.wired_records("enx*", "[]") == {}


class _Group:
    def __init__(self):
        self.calls = []
        self.state = 2

    def Reset(self):
        self.calls.append(("Reset",))

    def AddAddress(self, *args):
        self.calls.append(("AddAddress", *args))

    def Commit(self):
        self.calls.append(("Commit",))

    def GetState(self):
        return self.state


class _Server:
    def EntryGroupNew(self):
        return "/Client1/EntryGroup1"

    def GetState(self):
        return 2


def test_publisher_scopes_the_record_to_the_link_without_a_reverse_record():
    program = _program()
    group = _Group()
    publisher = program.Publisher("iii-wired.local", _Server(), lambda path: group)
    records = {3: ("enx806d97376322", ("10.42.0.15",))}

    assert publisher.publish(records) is True
    # Interface index 3 only (never AVAHI_IF_UNSPEC, which is every interface),
    # and no PTR: Avahi already maps 10.42.0.15 back to iii.local.
    assert group.calls == [
        ("Reset",),
        ("AddAddress", 3, -1, 16, "iii-wired.local", "10.42.0.15"),
        ("Commit",),
    ]
    assert program.AVAHI_PUBLISH_NO_REVERSE == 16

    group.calls.clear()
    assert publisher.publish(dict(records)) is False
    assert group.calls == []

    # The address changes: withdrawn and published again.
    assert publisher.publish({3: ("enx806d97376322", ("10.42.0.16",))}) is True
    assert group.calls[0] == ("Reset",) and group.calls[-1] == ("Commit",)

    # The link goes down: withdrawn (goodbye), nothing committed.
    group.calls.clear()
    assert publisher.publish({}) is True
    assert group.calls == [("Reset",)]

    # A name collision is retried on the next check.
    publisher.publish(records)
    group.state = 3
    group.calls.clear()
    assert publisher.publish(records) is True
    assert ("Commit",) in group.calls


def _mdns_unit() -> str:
    return _render(MDNS_UNIT_TEMPLATE)


def test_wired_name_unit_follows_avahi_and_restarts():
    unit = _mdns_unit()
    lines = unit.splitlines()
    assert (
        "ExecStart=/usr/bin/python3 /usr/local/libexec/iii/iii-wired-mdns "
        "--name iii-wired.local --interfaces 'enx*'"
    ) in lines
    assert "Requires=avahi-daemon.service" in lines
    assert "After=avahi-daemon.service" in lines
    assert "PartOf=avahi-daemon.service" in lines
    assert "Restart=always" in lines
    assert "DynamicUser=yes" in lines
    assert "WantedBy=multi-user.target" in lines


def test_wired_name_is_installed_and_enabled_by_provisioning():
    values = yaml.safe_load(VARS.read_text(encoding="utf-8"))
    assert values["iii_workstation_mdns_name"] == "iii-wired.local"
    assert "python3-dbus" in values["iii_host_packages"]
    assert "avahi-daemon" in values["iii_host_packages"]
    tasks = {task["name"]: task for task in _tasks()}
    program = tasks["Install the wired mDNS name publisher"]
    assert program["ansible.builtin.copy"]["src"] == "iii-wired-mdns.py"
    assert program["ansible.builtin.copy"]["dest"] == "{{ iii_wired_mdns_program }}"
    assert program["ansible.builtin.copy"]["mode"] == "0755"
    assert program["notify"] == "Restart the wired mDNS name"
    unit = tasks["Install the wired mDNS name unit"]
    assert unit["ansible.builtin.template"]["dest"] == "/etc/systemd/system/{{ iii_wired_mdns_unit }}"
    assert unit["notify"] == "Restart the wired mDNS name"
    enable = tasks["Publish the wired mDNS name on the workstation link"]["ansible.builtin.systemd_service"]
    assert enable == {
        "name": "{{ iii_wired_mdns_unit }}", "state": "started", "enabled": True, "daemon_reload": True,
    }
    restart = next(handler for handler in _handlers() if handler["name"] == "Restart the wired mDNS name")
    assert restart["ansible.builtin.systemd_service"]["state"] == "restarted"
    # iii.local stays Avahi's own host name: Avahi itself is unchanged.
    assert tasks["Publish the aircraft hostname on local networks"]["ansible.builtin.systemd_service"] == {
        "name": "avahi-daemon.service", "state": "started", "enabled": True,
    }
