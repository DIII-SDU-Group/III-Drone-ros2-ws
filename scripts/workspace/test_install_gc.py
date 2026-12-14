from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "install_gc.py"
SPEC = spec_from_file_location("install_gc", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
install_gc = module_from_spec(SPEC)
sys.modules[SPEC.name] = install_gc
SPEC.loader.exec_module(install_gc)
CLI_PACKAGE_ROOT = SCRIPT.parents[1] / "tools/III-Drone-CLI"
sys.path.insert(0, str(CLI_PACKAGE_ROOT))
from iii.qgc import _unit_selects_binary


REAL_CROSS_BUILDER_STATE = install_gc.cross_builder_state

def _write(path: Path, contents: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")
    path.chmod(mode)


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "checkout"
    for relative in (
        "tools/III-Drone-CLI/iii",
        "src/III-Drone-Contracts/iii_drone_contracts",
        "src/III-Drone-GC/docker",
        "src/III-Drone-GC/frontend",
        "scripts/workspace",
        "deps",
    ):
        (root / relative).mkdir(parents=True)
    _write(root / "tools/III-Drone-CLI/setup.py", "from setuptools import setup\n")
    _write(root / "tools/III-Drone-CLI/iii/__init__.py", "")
    _write(
        root / "tools/III-Drone-CLI/dirty-checkout-change.py",
        "preserve installed source\n",
    )
    _write(root / "tools/III-Drone-CLI/.git", "gitdir: ../.git/modules/cli\n")
    _write(root / "src/III-Drone-Contracts/setup.py", "from setuptools import setup\n")
    _write(root / "src/III-Drone-Contracts/iii_drone_contracts/__init__.py", "")
    _write(root / "src/III-Drone-GC/docker-compose.prod.yml", "services: {}\n")
    _write(root / "src/III-Drone-GC/docker/proxy.Dockerfile", "FROM scratch\n")
    _write(root / "src/III-Drone-GC/frontend/Dockerfile", "FROM scratch\n")
    _write(root / "src/III-Drone-GC/frontend/package.json", "{}\n")
    _write(root / "src/III-Drone-GC/frontend/package-lock.json", "{}\n")
    _write(root / "src/III-Drone-GC/dirty-local-change.txt", "preserve me\n")
    _write(root / "Dockerfile.cc", "FROM scratch AS cross-compiler\n")
    _write(root / "entrypoint_cc.sh", "#!/bin/sh\n", 0o755)
    _write(root / "cc_ws/arm64-toolchain.cmake", "set(CMAKE_SYSTEM_NAME Linux)\n")
    _write(root / "cc_ws/ros-snapshot-builder.asc", "key\n")
    _write(root / "cc_ws/run-target-emulated.sh", "#!/bin/sh\n", 0o755)
    _write(
        root / "scripts/workspace/iii_ground_control.sh", "#!/usr/bin/env bash\n", 0o755
    )
    pin = {
        "architecture": "x86_64",
        "sha256": "",
        "source_commit": "e0816c957602789200ae5ba0af45217f0f2f1db4",
        "size": 0,
        "url": "https://example.invalid/QGroundControl.AppImage",
        "version": "test",
    }
    (root / "deps/qgroundcontrol.json").write_text(json.dumps(pin), encoding="utf-8")
    return root


def _configure(monkeypatch, tmp_path: Path, root: Path, asset: Path):
    # No chrony here unless a test gives it one: never this machine's /etc.
    monkeypatch.setattr(install_gc, "CHRONY_CONF_DIR", tmp_path / "no-chrony" / "conf.d")
    monkeypatch.setattr(install_gc, "REPO_ROOT", root)
    monkeypatch.setattr(install_gc, "PIN_PATH", root / "deps/qgroundcontrol.json")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("III_GC_INSTALL_ROOT", str(tmp_path / "install root"))
    raw = asset.read_bytes()
    pin = json.loads((root / "deps/qgroundcontrol.json").read_text(encoding="utf-8"))
    pin.update(size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    (root / "deps/qgroundcontrol.json").write_text(json.dumps(pin), encoding="utf-8")
    monkeypatch.setattr(install_gc, "load_pin", lambda: pin)

    def source_identity():
        hashes = {}
        for relative in install_gc.SNAPSHOT_PATHS:
            source = root / relative
            if source.is_dir():
                hashes[relative.as_posix()] = install_gc._tree_hash(source)[0]
            else:
                hashes[relative.as_posix()] = install_gc._sha256(source)
        return {
            "checkout": str(root),
            "revision": "a" * 40,
            "dirty": True,
            "status_porcelain": [" M src/III-Drone-GC/dirty-local-change.txt"],
            "content_sha256": hashes,
        }

    monkeypatch.setattr(install_gc, "_source_identity", source_identity)
    # The real image build is slow and needs Docker; tests record the request
    # and treat the image as current unless they say otherwise.
    monkeypatch.setattr(install_gc, "cross_builder_state", lambda _inputs_hash: "current")
    builds = []
    monkeypatch.setattr(
        install_gc,
        "_build_cross_builder",
        lambda inputs_hash, *, register_emulation: builds.append(
            (inputs_hash, register_emulation)
        ),
    )
    return builds


def _fake_run(monkeypatch):
    commands = []

    def fake_run(command, *, check=True, environment=None):
        commands.append((list(command), environment))
        if len(command) >= 4 and command[1:3] == ["-m", "venv"]:
            venv = Path(command[3])
            _write(venv / "bin/python", "#!/bin/sh\nexit 0\n", 0o755)
            _write(venv / "pyvenv.cfg", "home = /usr/bin\n")
            return subprocess.CompletedProcess(command, 0, "", "")
        if "-m" in command and "pip" in command and "install" in command:
            _write(
                Path(command[0]).parent / "iii",
                f"#!{command[0]}\necho native-iii\n",
                0o755,
            )
        if command[-1:] == ["--help"]:
            assert Path(command[0]).is_file()
        if command[:2] == ["docker", "compose"]:
            assert "up" not in command
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(install_gc, "_run", fake_run)
    return commands


def test_qgc_manifest_pins_confirmed_linux_asset_and_source_commit():
    pin = json.loads((SCRIPT.parents[1] / "deps/qgroundcontrol.json").read_text())

    assert pin == {
        "architecture": "x86_64",
        "sha256": "06969c67ef58ea063def0a8271447a1cc385438c4a7df36813315b4475146737",
        "size": 180816376,
        "source_commit": "e0816c957602789200ae5ba0af45217f0f2f1db4",
        "url": "https://github.com/mavlink/qgroundcontrol/releases/download/v5.0.8/QGroundControl-x86_64.AppImage",
        "version": "5.0.8",
    }


@pytest.mark.parametrize("profile", ["dev", "deploy"])
def test_install_stages_verified_asset_cli_and_buildable_snapshot_without_starting_services(
    monkeypatch, tmp_path, profile
):
    root = _repo(tmp_path)
    asset = tmp_path / "qgc.AppImage"
    asset.write_bytes(b"test pinned AppImage")
    _configure(monkeypatch, tmp_path, root, asset)
    monkeypatch.setattr(install_gc, "check_prerequisites", lambda: None)
    commands = _fake_run(monkeypatch)

    plan = install_gc.install(profile, qgc_asset=asset)

    install_root = Path(plan["install_root"])
    assert (
        install_root / "qgc/QGroundControl.AppImage"
    ).read_bytes() == asset.read_bytes()
    assert json.loads((install_root / "qgroundcontrol.json").read_text()) == json.loads(
        (root / "deps/qgroundcontrol.json").read_text()
    )
    metadata = json.loads((install_root / "install.json").read_text())
    assert metadata["profile"] == profile
    assert metadata["checkout"]["revision"] == "a" * 40
    assert metadata["checkout"]["dirty"] is True
    snapshot = install_root / "workspace"
    assert (
        snapshot / "src/III-Drone-GC/dirty-local-change.txt"
    ).read_text() == "preserve me\n"
    assert (
        snapshot / "tools/III-Drone-CLI/dirty-checkout-change.py"
    ).read_text() == "preserve installed source\n"
    assert not (snapshot / "tools/III-Drone-CLI/.git").exists()
    assert (snapshot / "source-manifest.json").is_file()
    assert Path(plan["ui_launcher"]).is_file()
    assert Path(plan["host_cli"]).is_file()
    assert os.access(plan["host_cli"], os.X_OK)
    assert str(install_root / "venv/bin/iii") in Path(plan["host_cli"]).read_text()
    unit = Path(plan["qgc_service"])
    assert f'ExecStart="{plan["qgc"]}"' in unit.read_text()
    assert "KillSignal=SIGINT\nTimeoutStopSec=20\n" in unit.read_text()
    cli_script = install_root / "venv/bin/iii"
    assert cli_script.read_text().splitlines()[0] == f"#!{install_root}/venv/bin/python"
    assert "III_GC_INSTALL_ROOT" in Path(plan["host_cli"]).read_text()
    systemd_show = {"ExecStart": f"{{ path={plan['qgc']} ; argv[]={plan['qgc']} }}"}
    assert _unit_selects_binary(systemd_show, plan["qgc"])
    compose_calls = [
        command
        for command, _environment in commands
        if command[:2] == ["docker", "compose"]
    ]
    assert any(command[-2:] == ["config", "--quiet"] for command in compose_calls)
    assert any(command[-1:] == ["build"] for command in compose_calls)
    assert all("up" not in command for command in compose_calls)
    assert [
        command[-1]
        for command, _environment in commands
        if command[:2] == ["systemctl", "--user"]
    ] == ["daemon-reload"]
    pip_call = next(
        command
        for command, _environment in commands
        if "pip" in command and "install" in command
    )
    staged_contracts, staged_cli = map(Path, pip_call[-2:])
    assert staged_contracts.as_posix().endswith("/workspace/src/III-Drone-Contracts")
    assert staged_cli.as_posix().endswith("/workspace/tools/III-Drone-CLI")
    assert staged_contracts.parents[1] == staged_cli.parents[1]


def test_checkout_change_during_staging_is_rejected_before_promotion(
    monkeypatch, tmp_path
):
    root = _repo(tmp_path)
    asset = tmp_path / "qgc.AppImage"
    asset.write_bytes(b"test pinned AppImage")
    _configure(monkeypatch, tmp_path, root, asset)
    baseline = install_gc._source_identity()
    calls = 0

    def identity_changes_at_final_check():
        nonlocal calls
        calls += 1
        if calls < 3:
            return baseline
        changed = dict(baseline)
        changed["content_sha256"] = {
            **baseline["content_sha256"],
            "tools/III-Drone-CLI": "f" * 64,
        }
        return changed

    monkeypatch.setattr(install_gc, "_source_identity", identity_changes_at_final_check)
    monkeypatch.setattr(install_gc, "check_prerequisites", lambda: None)
    _fake_run(monkeypatch)

    with pytest.raises(
        install_gc.InstallError, match="checkout inputs changed.*refusing promotion"
    ):
        install_gc.install("dev", qgc_asset=asset)

    assert calls == 3
    assert not Path(os.environ["III_GC_INSTALL_ROOT"]).exists()
    assert not (Path.home() / ".local/bin/iii").exists()
    assert not (Path.home() / ".config/systemd/user/iii-qgc.service").exists()


def test_rerun_replaces_managed_install_without_duplicate_host_paths(
    monkeypatch, tmp_path
):
    root = _repo(tmp_path)
    asset = tmp_path / "qgc.AppImage"
    asset.write_bytes(b"test pinned AppImage")
    _configure(monkeypatch, tmp_path, root, asset)
    monkeypatch.setattr(install_gc, "check_prerequisites", lambda: None)
    _fake_run(monkeypatch)

    first = install_gc.install("dev", qgc_asset=asset)
    operator_log = (
        Path.home() / ".local/state/iii/ground-control/ground-control-test.log"
    )
    _write(operator_log, "preserve operator evidence\n")
    second = install_gc.install("dev", qgc_asset=asset)

    assert first["install_root"] == second["install_root"]
    assert Path(second["host_cli"]).is_file()
    assert "managed by III GC installer" in Path(second["host_cli"]).read_text()
    assert Path(second["qgc_service"]).read_text().count("[Service]") == 1
    assert not list(Path(second["install_root"]).parent.glob(".gc.previous-*"))
    assert operator_log.read_text() == "preserve operator evidence\n"


def test_existing_unmanaged_install_root_is_preserved(monkeypatch, tmp_path):
    root = _repo(tmp_path)
    asset = tmp_path / "qgc.AppImage"
    asset.write_bytes(b"test pinned AppImage")
    _configure(monkeypatch, tmp_path, root, asset)
    monkeypatch.setattr(install_gc, "check_prerequisites", lambda: None)
    commands = _fake_run(monkeypatch)
    occupied = Path(os.environ["III_GC_INSTALL_ROOT"])
    _write(occupied / "important.txt", "keep this\n")

    with pytest.raises(install_gc.InstallError, match="unmanaged install root"):
        install_gc.install("dev", qgc_asset=asset)

    assert (occupied / "important.txt").read_text() == "keep this\n"
    assert not (Path.home() / ".local/bin/iii").exists()
    assert commands == []


def _legacy_cli_text() -> str:
    return (
        "#!/usr/bin/python3\n"
        "# EASY-INSTALL-ENTRY-SCRIPT: 'iii','console_scripts','iii'\n"
        "import re\nimport sys\n"
        "__requires__ = 'iii'\n"
        "from importlib.metadata import distribution\n"
        "def importlib_load_entry_point(spec, group, name):\n"
        "    return next(ep.load() for ep in distribution('iii').entry_points)\n"
        "load_entry_point = importlib_load_entry_point\n"
        "if __name__ == '__main__':\n"
        "    sys.exit(load_entry_point('iii', 'console_scripts', 'iii')())\n"
    )


def _legacy_unit_text(home: Path) -> str:
    root = home / ".local/share/iii"
    qgc = root / "gc-applications/qgc/current/QGroundControl.AppImage"
    runtime_iii = root / "gc-runtime/venv/bin/iii"
    return (
        "[Unit]\n"
        "Description=III pinned host-native QGroundControl\n"
        "PartOf=graphical-session.target\n"
        "After=graphical-session.target network-online.target\n"
        f"ConditionPathIsExecutable={qgc}\n\n"
        "[Service]\nType=simple\n"
        "Environment=APPIMAGE_EXTRACT_AND_RUN=1\n"
        f"ExecStartPre={runtime_iii} qgc status --require-selected --output=json\n"
        f"ExecStart={qgc}\n"
        f"ExecStopPost={root}/gc-runtime/venv/bin/iii-qgc-config-clean-exit\n"
        "Restart=on-failure\nRestartSec=3\nTimeoutStopSec=20\n"
    )


def test_known_legacy_entry_script_and_active_unit_are_backed_up_and_migrated(
    monkeypatch, tmp_path
):
    root = _repo(tmp_path)
    asset = tmp_path / "qgc.AppImage"
    asset.write_bytes(b"test pinned AppImage")
    _configure(monkeypatch, tmp_path, root, asset)
    monkeypatch.setattr(install_gc, "check_prerequisites", lambda: None)
    commands = _fake_run(monkeypatch)
    home = Path.home()
    old_cli = home / ".local/bin/iii"
    old_unit = home / ".config/systemd/user/iii-qgc.service"
    old_cli.parent.mkdir(parents=True, exist_ok=True)
    old_unit.parent.mkdir(parents=True, exist_ok=True)
    _write(old_cli, _legacy_cli_text(), 0o755)
    legacy_unit = _legacy_unit_text(home)
    _write(old_unit, legacy_unit)

    plan = install_gc.install("dev", qgc_asset=asset)

    backup_dirs = list((home / ".local/share/iii/gc-migration-backups").iterdir())
    assert len(backup_dirs) == 1
    backup = backup_dirs[0]
    assert (backup / "iii").read_text() == _legacy_cli_text()
    assert (backup / "iii-qgc.service").read_text() == legacy_unit
    assert json.loads((backup / "backup.json").read_text())["files"].keys() == {
        "iii",
        "iii-qgc.service",
    }
    assert (
        Path(plan["host_cli"])
        .read_text()
        .startswith("#!/bin/sh\n# managed by III GC installer")
    )
    assert 'ExecStart="' + plan["qgc"] + '"' in Path(plan["qgc_service"]).read_text()
    systemctl = [
        command
        for command, _environment in commands
        if command[:2] == ["systemctl", "--user"]
    ]
    assert systemctl == [["systemctl", "--user", "daemon-reload"]]


def test_cli_wrapper_clears_inherited_pythonpath_and_overwrites_install_root(
    monkeypatch, tmp_path
):
    root = _repo(tmp_path)
    asset = tmp_path / "qgc.AppImage"
    asset.write_bytes(b"test pinned AppImage")
    _configure(monkeypatch, tmp_path, root, asset)
    monkeypatch.setattr(install_gc, "check_prerequisites", lambda: None)
    _fake_run(monkeypatch)
    plan = install_gc.install("deploy", qgc_asset=asset)
    cli_script = Path(plan["cli"])
    _write(
        cli_script,
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "print(json.dumps({'env': {key: os.environ.get(key) for key in "
        "('PYTHONPATH', 'III_GC_INSTALL_ROOT', 'III_GC_INSTALL_PROFILE')}, "
        "'args': sys.argv[1:]}))\n",
        0o755,
    )

    completed = subprocess.run(
        [plan["host_cli"], "system", "status"],
        check=True,
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PYTHONPATH": "/contaminated/workspace",
            "III_GC_INSTALL_ROOT": "/wrong/install",
        },
    )

    actual = json.loads(completed.stdout)
    assert actual["env"]["PYTHONPATH"] is None
    assert actual["env"]["III_GC_INSTALL_ROOT"] == plan["install_root"]
    assert actual["env"]["III_GC_INSTALL_PROFILE"] == "deploy"
    assert actual["args"] == ["system", "status"]


def test_unrelated_user_cli_or_unit_is_preserved_and_rejected(monkeypatch, tmp_path):
    root = _repo(tmp_path)
    asset = tmp_path / "qgc.AppImage"
    asset.write_bytes(b"test pinned AppImage")
    _configure(monkeypatch, tmp_path, root, asset)
    monkeypatch.setattr(install_gc, "check_prerequisites", lambda: None)
    home = Path.home()
    old_cli = home / ".local/bin/iii"
    old_cli.parent.mkdir(parents=True, exist_ok=True)
    _write(old_cli, "#!/bin/sh\necho unrelated\n", 0o755)

    with pytest.raises(install_gc.InstallError, match="unmanaged path"):
        install_gc.install("dev", qgc_asset=asset)
    assert old_cli.read_text() == "#!/bin/sh\necho unrelated\n"
    assert not Path(os.environ["III_GC_INSTALL_ROOT"]).exists()

    old_cli.unlink()
    unit = home / ".config/systemd/user/iii-qgc.service"
    unit.parent.mkdir(parents=True, exist_ok=True)
    _write(unit, "[Unit]\nDescription=Unrelated service\n")
    with pytest.raises(install_gc.InstallError, match="unmanaged unit"):
        install_gc.install("dev", qgc_asset=asset)
    assert "Unrelated service" in unit.read_text()
    assert not Path(os.environ["III_GC_INSTALL_ROOT"]).exists()


def test_post_promotion_failure_rolls_back_files_and_install_root(
    monkeypatch, tmp_path
):
    root = _repo(tmp_path)
    asset = tmp_path / "qgc.AppImage"
    asset.write_bytes(b"test pinned AppImage")
    _configure(monkeypatch, tmp_path, root, asset)
    monkeypatch.setattr(install_gc, "check_prerequisites", lambda: None)
    commands = _fake_run(monkeypatch)
    base_run = install_gc._run
    reload_count = 0

    def fail_first_reload(command, *, check=True, environment=None):
        nonlocal reload_count
        if command[:2] == ["systemctl", "--user"]:
            reload_count += 1
            if reload_count == 1:
                commands.append((list(command), environment))
                raise install_gc.InstallError(
                    "command failed (1): systemctl --user daemon-reload\nreload failed"
                )
        return base_run(command, check=check, environment=environment)

    monkeypatch.setattr(install_gc, "_run", fail_first_reload)
    home = Path.home()
    old_cli = home / ".local/bin/iii"
    old_unit = home / ".config/systemd/user/iii-qgc.service"
    _write(old_cli, _legacy_cli_text(), 0o755)
    legacy_unit = _legacy_unit_text(home)
    _write(old_unit, legacy_unit)

    with pytest.raises(install_gc.InstallError, match="reload failed"):
        install_gc.install("dev", qgc_asset=asset)

    assert old_cli.read_text() == _legacy_cli_text()
    assert old_unit.read_text() == legacy_unit
    assert not Path(os.environ["III_GC_INSTALL_ROOT"]).exists()
    assert [
        command
        for command, _environment in commands
        if command[:2] == ["systemctl", "--user"]
    ] == [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "daemon-reload"],
    ]


def test_dry_run_reports_stable_paths_without_creating_install_root(
    monkeypatch, tmp_path
):
    root = _repo(tmp_path)
    asset = tmp_path / "unused.asset"
    asset.write_bytes(b"not used for dry-run")
    _configure(monkeypatch, tmp_path, root, asset)
    monkeypatch.setattr(
        install_gc,
        "check_prerequisites",
        lambda: pytest.fail("dry-run checked host deps"),
    )

    plan = install_gc.install("deploy", dry_run=True)

    assert plan["profile"] == "deploy"
    assert plan["qgc"].endswith("/qgc/QGroundControl.AppImage")
    assert plan["cli"].endswith("/venv/bin/iii")
    assert plan["qgc_service"].endswith("/.config/systemd/user/iii-qgc.service")
    assert not Path(plan["install_root"]).exists()


def test_missing_prerequisite_fails_before_any_install_mutation(monkeypatch, tmp_path):
    root = _repo(tmp_path)
    asset = tmp_path / "qgc.AppImage"
    asset.write_bytes(b"test pinned AppImage")
    _configure(monkeypatch, tmp_path, root, asset)
    monkeypatch.setattr(
        install_gc,
        "check_prerequisites",
        lambda: (_ for _ in ()).throw(
            install_gc.InstallError("Docker Compose is unavailable")
        ),
    )

    with pytest.raises(install_gc.InstallError, match="Docker Compose"):
        install_gc.install("dev", qgc_asset=asset)

    assert not Path(os.environ["III_GC_INSTALL_ROOT"]).exists()
    assert not (Path.home() / ".local/bin/iii").exists()


def test_qgc_hash_and_size_mismatch_are_rejected_before_promotion(
    monkeypatch, tmp_path
):
    root = _repo(tmp_path)
    asset = tmp_path / "corrupt.asset"
    asset.write_bytes(b"corrupt")
    _configure(monkeypatch, tmp_path, root, asset)
    pin = json.loads((root / "deps/qgroundcontrol.json").read_text())
    pin["sha256"] = "0" * 64
    pin["size"] = len(asset.read_bytes()) + 1
    monkeypatch.setattr(install_gc, "load_pin", lambda: pin)
    monkeypatch.setattr(install_gc, "check_prerequisites", lambda: None)

    with pytest.raises(install_gc.InstallError, match="size mismatch"):
        install_gc.install("dev", qgc_asset=asset)

    assert not Path(os.environ["III_GC_INSTALL_ROOT"]).exists()


def test_qgc_digest_mismatch_is_rejected_when_size_matches(monkeypatch, tmp_path):
    root = _repo(tmp_path)
    asset = tmp_path / "corrupt.asset"
    asset.write_bytes(b"wrong bytes")
    _configure(monkeypatch, tmp_path, root, asset)
    pin = json.loads((root / "deps/qgroundcontrol.json").read_text())
    pin["sha256"] = "0" * 64
    monkeypatch.setattr(install_gc, "load_pin", lambda: pin)
    monkeypatch.setattr(install_gc, "check_prerequisites", lambda: None)

    with pytest.raises(install_gc.InstallError, match="SHA256 mismatch"):
        install_gc.install("deploy", qgc_asset=asset)

    assert not Path(os.environ["III_GC_INSTALL_ROOT"]).exists()


def test_installed_ground_control_launcher_uses_snapshot_root_override(tmp_path):
    launcher = Path(__file__).with_name("iii_ground_control.sh")
    installed_launcher = tmp_path / "installed/scripts/workspace/iii_ground_control.sh"
    installed_launcher.parent.mkdir(parents=True)
    installed_launcher.write_bytes(launcher.read_bytes())
    installed_launcher.chmod(0o755)
    configured_root = tmp_path / "stable snapshot root"
    completed = subprocess.run(
        [str(installed_launcher), "start", "--dry-run"],
        check=True,
        text=True,
        capture_output=True,
        env={
            **os.environ,
            "III_GC_WORKSPACE_ROOT": str(configured_root),
            "III_GC_LOCK_PATH": str(tmp_path / "gc.lock"),
        },
    )

    assert (
        f"Compose file: {configured_root}/src/III-Drone-GC/docker-compose.prod.yml"
        in completed.stdout
    )


def _image_label(monkeypatch, label):
    """Answer `docker image inspect` with this label, or as a missing image."""

    commands = _fake_run(monkeypatch)
    fake_run = install_gc._run
    monkeypatch.setattr(install_gc, "cross_builder_state", REAL_CROSS_BUILDER_STATE)

    def run(command, *, check=True, environment=None):
        if command[:3] == ["docker", "image", "inspect"]:
            commands.append((list(command), environment))
            if label is None:
                return subprocess.CompletedProcess(command, 1, "", "No such image")
            return subprocess.CompletedProcess(command, 0, label + "\n", "")
        return fake_run(command, check=check, environment=environment)

    monkeypatch.setattr(install_gc, "_run", run)
    return commands


@pytest.mark.parametrize("profile", ["dev", "deploy"])
def test_install_builds_a_missing_cross_builder_image(monkeypatch, tmp_path, profile):
    root = _repo(tmp_path)
    asset = tmp_path / "qgc.AppImage"
    asset.write_bytes(b"test pinned AppImage")
    builds = _configure(monkeypatch, tmp_path, root, asset)
    monkeypatch.setattr(install_gc, "check_prerequisites", lambda: None)
    _image_label(monkeypatch, None)

    plan = install_gc.install(profile, qgc_asset=asset, register_emulation=True)

    assert plan["cross_builder"] == f"build {install_gc.CROSS_BUILDER_IMAGE} (missing)"
    assert builds == [(install_gc.cross_builder_inputs_hash(), True)]


def test_a_current_cross_builder_image_is_reused(monkeypatch, tmp_path):
    root = _repo(tmp_path)
    asset = tmp_path / "qgc.AppImage"
    asset.write_bytes(b"test pinned AppImage")
    builds = _configure(monkeypatch, tmp_path, root, asset)
    monkeypatch.setattr(install_gc, "check_prerequisites", lambda: None)
    _image_label(monkeypatch, install_gc.cross_builder_inputs_hash())

    plan = install_gc.install("deploy", qgc_asset=asset)

    assert plan["cross_builder"] == f"{install_gc.CROSS_BUILDER_IMAGE} is current"
    assert builds == []


def test_a_changed_toolchain_input_makes_the_image_outdated(monkeypatch, tmp_path):
    root = _repo(tmp_path)
    asset = tmp_path / "qgc.AppImage"
    asset.write_bytes(b"test pinned AppImage")
    builds = _configure(monkeypatch, tmp_path, root, asset)
    monkeypatch.setattr(install_gc, "check_prerequisites", lambda: None)
    built_from = install_gc.cross_builder_inputs_hash()
    _write(root / "cc_ws/arm64-toolchain.cmake", "set(CMAKE_SYSTEM_NAME Linux) # changed\n")
    _image_label(monkeypatch, built_from)

    plan = install_gc.install("deploy", qgc_asset=asset)

    assert plan["cross_builder"].endswith("(outdated)")
    assert builds == [(install_gc.cross_builder_inputs_hash(), False)]
    assert builds[0][0] != built_from


def test_local_cc_ws_leftovers_are_no_cross_builder_input(monkeypatch, tmp_path):
    root = _repo(tmp_path)
    monkeypatch.setattr(install_gc, "REPO_ROOT", root)
    built_from = install_gc.cross_builder_inputs_hash()
    _write(root / "cc_ws/src/old_repo/a.cpp", "int main() {}\n")
    _write(root / "cc_ws/setup/paths.bash", "export X=1\n")

    assert install_gc.cross_builder_inputs_hash() == built_from


def test_skip_cross_builder_neither_inspects_nor_builds(monkeypatch, tmp_path):
    root = _repo(tmp_path)
    asset = tmp_path / "qgc.AppImage"
    asset.write_bytes(b"test pinned AppImage")
    builds = _configure(monkeypatch, tmp_path, root, asset)
    monkeypatch.setattr(install_gc, "check_prerequisites", lambda: None)
    commands = _image_label(monkeypatch, None)

    plan = install_gc.install("deploy", qgc_asset=asset, cross_builder=False)

    assert plan["cross_builder"] == "skipped (--skip-cross-builder)"
    assert builds == []
    assert not any(command[:3] == ["docker", "image", "inspect"] for command, _ in commands)


def test_a_failed_image_build_leaves_no_install(monkeypatch, tmp_path):
    root = _repo(tmp_path)
    asset = tmp_path / "qgc.AppImage"
    asset.write_bytes(b"test pinned AppImage")
    _configure(monkeypatch, tmp_path, root, asset)
    monkeypatch.setattr(install_gc, "check_prerequisites", lambda: None)
    _image_label(monkeypatch, None)

    def fail(_inputs_hash, *, register_emulation):
        raise install_gc.InstallError("the ARM64 cross-builder image build failed (1)")

    monkeypatch.setattr(install_gc, "_build_cross_builder", fail)

    with pytest.raises(install_gc.InstallError, match="cross-builder image build failed"):
        install_gc.install("deploy", qgc_asset=asset)

    assert not Path(os.environ["III_GC_INSTALL_ROOT"]).exists()
    assert not (Path.home() / ".local/bin/iii").exists()


def test_missing_arm64_emulation_is_refused_unless_registration_is_requested(
    monkeypatch, tmp_path
):
    binfmt = tmp_path / "qemu-aarch64"
    monkeypatch.setattr(install_gc, "ARM64_BINFMT", binfmt)
    calls = []

    def run(command, *, check=True, environment=None):
        calls.append(list(command))
        if command[:3] == ["docker", "run", "--privileged"]:
            binfmt.write_text("enabled\ninterpreter /usr/bin/qemu-aarch64\n")
        return subprocess.CompletedProcess(command, 0, "", "")

    builds = []
    monkeypatch.setattr(install_gc, "_run", run)
    monkeypatch.setattr(
        install_gc.subprocess,
        "run",
        lambda command, **_kwargs: builds.append(list(command))
        or subprocess.CompletedProcess(command, 0),
    )

    with pytest.raises(install_gc.InstallError, match="--register-arm64-emulation"):
        install_gc._build_cross_builder("f" * 64, register_emulation=False)
    assert builds == []
    assert not any(call[:2] == ["docker", "run"] for call in calls)

    install_gc._build_cross_builder("f" * 64, register_emulation=True)

    assert ["docker", "run", "--privileged", "--rm", install_gc.BINFMT_IMAGE,
            "--install", "arm64"] in calls
    (build,) = builds
    assert build[:3] == ["docker", "buildx", "build"]
    assert build[build.index("--target") + 1] == "cross-compiler"
    assert build[build.index("-t") + 1] == install_gc.CROSS_BUILDER_IMAGE
    assert f"{install_gc.CROSS_BUILDER_LABEL}={'f' * 64}" in build
    assert "--load" in build



# ------------------------------------------------- rerun: skip what is current


GUI_IMAGES = ("iii-drone-gc-frontend", "iii-drone-gc-proxy")


class FakeDocker:
    """`docker compose config/build` and `docker image inspect` with image IDs."""

    def __init__(self, monkeypatch):
        self.commands = _fake_run(monkeypatch)
        self.ids: dict[str, str] = {}
        self.builds = 0
        base = install_gc._run

        def run(command, *, check=True, environment=None):
            if command[:2] == ["docker", "compose"] and command[-3:] == [
                "config",
                "--format",
                "json",
            ]:
                self.commands.append((list(command), environment))
                tag = environment["III_GC_IMAGE_TAG"]
                services = {
                    name: {"image": f"{name}:{tag}", "build": {"context": command[-4]}}
                    for name in GUI_IMAGES
                }
                return subprocess.CompletedProcess(
                    command, 0, json.dumps({"services": services}), ""
                )
            if command[:2] == ["docker", "compose"] and command[-1] == "build":
                self.builds += 1
                tag = environment["III_GC_IMAGE_TAG"]
                for name in GUI_IMAGES:
                    self.ids[f"{name}:{tag}"] = f"sha256:{self.builds:064d}"
            if command[:3] == ["docker", "image", "inspect"]:
                self.commands.append((list(command), environment))
                image_id = self.ids.get(command[-1])
                if image_id is None:
                    return subprocess.CompletedProcess(command, 1, "", "No such image")
                return subprocess.CompletedProcess(command, 0, image_id + "\n", "")
            return base(command, check=check, environment=environment)

        monkeypatch.setattr(install_gc, "_run", run)

    def reset(self):
        self.commands.clear()

    def venv_created(self):
        return any(command[1:3] == ["-m", "venv"] for command, _ in self.commands)

    def pip_installs(self):
        return [
            command
            for command, _ in self.commands
            if "pip" in command and "install" in command
        ]

    def compose_builds(self):
        return [
            command
            for command, _ in self.commands
            if command[:2] == ["docker", "compose"] and command[-1] == "build"
        ]


@pytest.fixture
def rerun(monkeypatch, tmp_path):
    root = _repo(tmp_path)
    asset = tmp_path / "qgc.AppImage"
    asset.write_bytes(b"test pinned AppImage")
    builds = _configure(monkeypatch, tmp_path, root, asset)
    monkeypatch.setattr(install_gc, "check_prerequisites", lambda: None)
    docker = FakeDocker(monkeypatch)
    acquisitions = []
    real_download = install_gc._download_qgc

    def download(pin, destination, local_asset):
        acquisitions.append(destination)
        real_download(pin, destination, local_asset)

    monkeypatch.setattr(install_gc, "_download_qgc", download)

    class Rerun:
        pass

    state = Rerun()
    state.root, state.asset, state.docker = root, asset, docker
    state.acquisitions, state.cross_builds = acquisitions, builds
    state.install_root = Path(os.environ["III_GC_INSTALL_ROOT"])

    def run(profile="deploy", **kwargs):
        docker.reset()
        acquisitions.clear()
        builds.clear()
        return install_gc.install(profile, qgc_asset=asset, **kwargs)

    state.run = run
    return state


def _steps(rerun_state):
    return json.loads((rerun_state.install_root / "install.json").read_text())["steps"]


def test_an_unchanged_rerun_skips_every_step_and_says_so(rerun, capsys):
    first = rerun.run()
    assert first["steps"] == {
        "prerequisites": "checked",
        "qgroundcontrol": "updated",
        "snapshot": "updated",
        "venv": "updated",
        "gui-images": "updated",
        "cross-builder": "up to date",
        "host-files": "updated",
        "aircraft-time": "skipped",
    }
    capsys.readouterr()

    second = rerun.run()

    assert second["steps"] == {
        "prerequisites": "checked",
        "qgroundcontrol": "up to date",
        "snapshot": "up to date",
        "venv": "up to date",
        "gui-images": "up to date",
        "cross-builder": "up to date",
        "host-files": "up to date",
        "aircraft-time": "skipped",
    }
    assert rerun.acquisitions == []
    assert not rerun.docker.venv_created()
    assert rerun.docker.pip_installs() == []
    assert rerun.docker.compose_builds() == []
    assert rerun.cross_builds == []
    stderr = capsys.readouterr().err
    assert "[2/8] QGroundControl AppImage: done (up to date) in " in stderr
    assert "[4/8] CLI venv (CLI and Contracts): done (up to date) in " in stderr
    assert "updated in" not in stderr
    assert "GC install finished in " in stderr
    assert ": 6 up to date, 0 updated" in stderr
    # The reused components are the installed ones, now in the new root.
    root = rerun.install_root
    assert (root / "qgc/QGroundControl.AppImage").read_bytes() == rerun.asset.read_bytes()
    assert (root / "venv/bin/iii").is_file()
    assert (root / "workspace/source-manifest.json").is_file()
    assert not list(root.parent.glob(".gc*previous-*"))


def test_changed_cli_sources_reinstall_the_packages_and_refresh_the_snapshot(
    rerun, capsys
):
    rerun.run()
    _write(rerun.root / "tools/III-Drone-CLI/iii/__init__.py", "VERSION = 'new'\n")
    capsys.readouterr()

    plan = rerun.run()

    assert plan["steps"]["venv"] == "updated"
    assert plan["steps"]["snapshot"] == "updated"
    assert plan["steps"]["qgroundcontrol"] == "up to date"
    assert not rerun.docker.venv_created()
    (pip,) = rerun.docker.pip_installs()
    assert pip[3:7] == ["install", "--no-deps", "--force-reinstall", "--no-build-isolation"]
    assert [Path(path).as_posix().split("/workspace/")[1] for path in pip[7:]] == [
        "src/III-Drone-Contracts",
        "tools/III-Drone-CLI",
    ]
    installed = rerun.install_root / "workspace/tools/III-Drone-CLI/iii/__init__.py"
    assert installed.read_text() == "VERSION = 'new'\n"
    metadata = json.loads((rerun.install_root / "install.json").read_text())
    assert (
        metadata["checkout"]["content_sha256"]["tools/III-Drone-CLI"]
        == install_gc._tree_hash(rerun.root / "tools/III-Drone-CLI")[0]
    )
    # The build context changed, so the GUI images are rebuilt (cheap when
    # Docker's layer cache holds).
    assert plan["steps"]["gui-images"] == "updated"
    assert "CLI or Contracts sources changed" in capsys.readouterr().err

    third = rerun.run()
    assert third["steps"]["venv"] == "up to date"
    assert third["steps"]["snapshot"] == "up to date"


def test_changed_requirements_rebuild_the_venv(rerun):
    rerun.run()
    _write(
        rerun.root / "tools/III-Drone-CLI/setup.py",
        "from setuptools import setup\nsetup(install_requires=['PyYAML'])\n",
    )

    plan = rerun.run()

    assert plan["steps"]["venv"] == "updated"
    assert rerun.docker.venv_created()
    (pip,) = rerun.docker.pip_installs()
    assert "--no-deps" not in pip


def test_a_new_requirement_file_rebuilds_the_venv(rerun):
    rerun.run()
    _write(rerun.root / "src/III-Drone-Contracts/pyproject.toml", "[project]\n")

    rerun.run()

    assert rerun.docker.venv_created()


def test_a_changed_gui_build_input_rebuilds_only_the_images(rerun):
    rerun.run()
    _write(rerun.root / "src/III-Drone-GC/frontend/package-lock.json", '{"v": 2}\n')

    plan = rerun.run()

    assert plan["steps"]["gui-images"] == "updated"
    assert len(rerun.docker.compose_builds()) == 1
    assert plan["steps"]["venv"] == "up to date"
    assert plan["steps"]["qgroundcontrol"] == "up to date"


def test_a_changed_compose_environment_rebuilds_the_images(rerun, monkeypatch):
    rerun.run()
    # The fake renders the build context only; the real config carries build
    # arguments such as III_GC_PROXY_PUBLIC_URL, so a different rendering is
    # what a changed environment looks like.
    real_config = install_gc._compose_config
    monkeypatch.setattr(
        install_gc,
        "_compose_config",
        lambda workspace, profile: (
            real_config(workspace, profile)[0] + "changed",
            real_config(workspace, profile)[1],
        ),
    )

    assert rerun.run()["steps"]["gui-images"] == "updated"


def test_missing_or_replaced_images_are_rebuilt(rerun):
    rerun.run()
    del rerun.docker.ids["iii-drone-gc-proxy:deploy"]

    assert rerun.run()["steps"]["gui-images"] == "updated"

    rerun.docker.ids["iii-drone-gc-proxy:deploy"] = "sha256:" + "e" * 64
    assert rerun.run()["steps"]["gui-images"] == "updated"
    assert rerun.run()["steps"]["gui-images"] == "up to date"


def test_a_deleted_or_broken_venv_is_rebuilt(rerun):
    rerun.run()
    shutil.rmtree(rerun.install_root / "venv")

    assert rerun.run()["steps"]["venv"] == "updated"
    assert rerun.docker.venv_created()

    (rerun.install_root / "venv/bin/iii").unlink()
    rerun.run()
    assert rerun.docker.venv_created()


def test_a_reused_venv_that_fails_its_check_is_rebuilt(rerun, monkeypatch):
    rerun.run()
    checks = []

    def failing_check(venv_path):
        checks.append(venv_path)
        return False

    monkeypatch.setattr(install_gc, "_check_venv", failing_check)

    plan = rerun.run()

    assert len(checks) == 1
    assert plan["steps"]["venv"] == "updated"
    assert rerun.docker.venv_created()


def test_a_missing_or_corrupt_appimage_is_acquired_again(rerun):
    rerun.run()
    appimage = rerun.install_root / "qgc/QGroundControl.AppImage"
    appimage.unlink()

    assert rerun.run()["steps"]["qgroundcontrol"] == "updated"
    assert len(rerun.acquisitions) == 1

    # Same size, other bytes, other modification time: the checksum decides.
    data = bytearray(appimage.read_bytes())
    data[0] ^= 0xFF
    appimage.unlink()
    appimage.write_bytes(bytes(data))
    appimage.chmod(0o755)
    os.utime(appimage, ns=(1, 1))

    assert rerun.run()["steps"]["qgroundcontrol"] == "updated"
    assert (
        rerun.install_root / "qgc/QGroundControl.AppImage"
    ).read_bytes() == rerun.asset.read_bytes()


def test_an_intact_appimage_without_a_matching_record_is_verified_not_downloaded(
    rerun, capsys
):
    rerun.run()
    appimage = rerun.install_root / "qgc/QGroundControl.AppImage"
    os.utime(appimage, ns=(1, 1))
    capsys.readouterr()

    assert rerun.run()["steps"]["qgroundcontrol"] == "up to date"
    assert rerun.acquisitions == []
    assert "checksum verified against the pin" in capsys.readouterr().err


def test_a_changed_pin_acquires_the_new_appimage(rerun, monkeypatch):
    rerun.run()
    rerun.asset.write_bytes(b"the next pinned AppImage")
    raw = rerun.asset.read_bytes()
    pin = {
        **install_gc.load_pin(),
        "version": "next",
        "size": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }
    monkeypatch.setattr(install_gc, "load_pin", lambda: pin)

    plan = rerun.run()

    assert plan["steps"]["qgroundcontrol"] == "updated"
    assert _steps(rerun)["qgroundcontrol"]["version"] == "next"


def test_force_redoes_every_step(rerun):
    rerun.run()

    plan = rerun.run(force=True)

    assert {name: plan["steps"][name] for name in install_gc.FORCEABLE_STEPS} == {
        name: "updated" for name in install_gc.FORCEABLE_STEPS
    }
    assert rerun.acquisitions and rerun.docker.venv_created()
    assert rerun.docker.compose_builds()
    assert rerun.cross_builds == [(install_gc.cross_builder_inputs_hash(), False)]


def test_force_step_redoes_only_that_step(rerun):
    rerun.run()

    plan = rerun.run(force_steps=["venv"])

    assert plan["steps"]["venv"] == "updated"
    assert rerun.docker.venv_created()
    assert rerun.acquisitions == []
    assert rerun.docker.compose_builds() == []
    assert rerun.cross_builds == []

    with pytest.raises(install_gc.InstallError, match="unknown --force-step"):
        rerun.run(force_steps=["everything"])


def test_force_step_is_an_installer_option():
    args = install_gc.build_parser().parse_args(
        ["--profile", "dev", "--force-step", "venv", "--force-step", "gui-images"]
    )
    assert args.force_step == ["venv", "gui-images"]
    assert install_gc.build_parser().parse_args(["--profile", "dev", "--force"]).force
    with pytest.raises(SystemExit):
        install_gc.build_parser().parse_args(["--profile", "dev", "--force-step", "x"])


def test_a_profile_change_redoes_the_profile_bound_steps(rerun):
    rerun.run("deploy")

    plan = rerun.run("dev")

    assert plan["steps"]["venv"] == "updated"
    assert plan["steps"]["gui-images"] == "updated"
    assert plan["steps"]["host-files"] == "updated"
    assert plan["steps"]["qgroundcontrol"] == "up to date"
    assert "III_GC_INSTALL_PROFILE=dev" in Path(plan["host_cli"]).read_text()


def test_a_changed_installer_invalidates_its_records(rerun, monkeypatch):
    rerun.run()
    monkeypatch.setattr(install_gc, "installer_sha256", lambda: "0" * 64)

    plan = rerun.run()

    assert plan["steps"]["venv"] == "updated"
    assert plan["steps"]["gui-images"] == "updated"
    assert rerun.docker.venv_created()


def test_an_install_recorded_before_step_records_reruns_the_steps(rerun):
    rerun.run()
    manifest = rerun.install_root / "install.json"
    metadata = json.loads(manifest.read_text())
    del metadata["steps"]
    manifest.write_text(json.dumps(metadata))

    plan = rerun.run()

    # The AppImage is checked against the pin by checksum instead.
    assert plan["steps"]["qgroundcontrol"] == "up to date"
    assert plan["steps"]["venv"] == "updated"
    assert plan["steps"]["gui-images"] == "updated"
    assert set(_steps(rerun)) == {
        "qgroundcontrol",
        "snapshot",
        "venv",
        "gui-images",
        "cross-builder",
    }


def test_a_failed_rerun_keeps_the_previous_install(rerun, monkeypatch):
    rerun.run()
    before = (rerun.install_root / "install.json").read_text()
    _write(rerun.root / "src/III-Drone-GC/frontend/package.json", '{"v": 2}\n')

    def fail(_workspace, _profile):
        raise install_gc.InstallError("compose build failed")

    monkeypatch.setattr(install_gc, "_compose_build", fail)

    with pytest.raises(install_gc.InstallError, match="compose build failed"):
        rerun.run()

    assert (rerun.install_root / "install.json").read_text() == before
    assert (rerun.install_root / "qgc/QGroundControl.AppImage").is_file()
    assert (rerun.install_root / "venv/bin/iii").is_file()


def test_dry_run_reports_the_step_decisions(rerun):
    rerun.run()
    _write(rerun.root / "tools/III-Drone-CLI/iii/__init__.py", "changed = True\n")

    plan = install_gc.install("deploy", dry_run=True)

    assert plan["steps"]["qgroundcontrol"] == "up to date"
    assert plan["steps"]["venv"].startswith("update (CLI or Contracts sources changed")


@pytest.mark.parametrize(
    ("forced", "record", "problem", "expected"),
    [
        (False, {"fingerprint": "a"}, None, (False, "up to date")),
        (False, {"fingerprint": "b"}, None, (True, "inputs changed")),
        (False, None, None, (True, "no record of an earlier install")),
        (False, {}, None, (True, "no record of an earlier install")),
        (False, "garbage", None, (True, "no record of an earlier install")),
        (False, {"fingerprint": "a"}, "venv missing", (True, "venv missing")),
        (True, {"fingerprint": "a"}, None, (True, "forced")),
    ],
)
def test_skip_decision(forced, record, problem, expected):
    assert (
        install_gc.decide(
            forced=forced, record=record, fingerprint="a", output_problem=problem
        )
        == expected
    )


def test_venv_fingerprints_separate_requirements_from_sources(monkeypatch, tmp_path):
    root = _repo(tmp_path)
    monkeypatch.setattr(install_gc, "REPO_ROOT", root)
    identity = {
        "content_sha256": {
            "tools/III-Drone-CLI": "1" * 64,
            "src/III-Drone-Contracts": "2" * 64,
            "src/III-Drone-GC": "3" * 64,
        }
    }
    base = install_gc.venv_fingerprints(identity, "deploy")

    gui_only = {"content_sha256": {**identity["content_sha256"], "src/III-Drone-GC": "4" * 64}}
    assert install_gc.venv_fingerprints(gui_only, "deploy") == base

    cli_changed = {"content_sha256": {**identity["content_sha256"], "tools/III-Drone-CLI": "5" * 64}}
    changed = install_gc.venv_fingerprints(cli_changed, "deploy")
    assert changed["requirements_fingerprint"] == base["requirements_fingerprint"]
    assert changed["sources_fingerprint"] != base["sources_fingerprint"]

    _write(root / "src/III-Drone-Contracts/setup.cfg", "[metadata]\n")
    assert (
        install_gc.venv_fingerprints(identity, "deploy")["requirements_fingerprint"]
        != base["requirements_fingerprint"]
    )
    assert (
        install_gc.venv_fingerprints(identity, "dev")["requirements_fingerprint"]
        != base["requirements_fingerprint"]
    )


def test_compose_config_fingerprint_ignores_the_staging_path(monkeypatch, tmp_path):
    def run(command, *, check=True, environment=None):
        workspace = command[command.index("-f") + 1].split("/src/III-Drone-GC/")[0]
        rendered = json.dumps(
            {"services": {"proxy": {"image": "proxy:dev", "build": {"context": workspace}}}}
        )
        return subprocess.CompletedProcess(command, 0, rendered, "")

    monkeypatch.setattr(install_gc, "_run", run)
    first = install_gc._compose_config(tmp_path / "stage-1/workspace", "dev")
    second = install_gc._compose_config(tmp_path / "stage-2/workspace", "dev")

    assert first == second
    assert first[1] == ["proxy:dev"]


@pytest.mark.parametrize("profile", ["dev", "deploy"])
def test_the_installed_launcher_runs_the_images_the_install_built(rerun, profile):
    """One source for the GUI image tag: install.json's gui_image_tag."""
    rerun.run(profile)
    metadata = json.loads((rerun.install_root / "install.json").read_text())
    tag = metadata["gui_image_tag"]
    assert tag == install_gc.gui_image_tag(profile)
    builds = [env["III_GC_IMAGE_TAG"] for command, env in rerun.docker.commands
              if command[:2] == ["docker", "compose"] and env]
    assert builds and set(builds) == {tag}
    assert set(metadata["steps"]["gui-images"]["images"]) == {f"{name}:{tag}" for name in GUI_IMAGES}

    # The installed launcher (the real script in the snapshot) starts Compose
    # with that tag, even when the environment or the env file says another.
    launcher = rerun.install_root / "workspace/scripts/workspace/iii_ground_control.sh"
    launcher.write_bytes((SCRIPT.parent / "workspace/iii_ground_control.sh").read_bytes())
    launcher.chmod(0o755)
    env_file = rerun.install_root / "gc.env"
    env_file.write_text("III_GC_IMAGE_TAG=workspace\n")
    environment = {**os.environ, "III_GC_ENV_FILE": str(env_file), "III_GC_IMAGE_TAG": "stale",
                   "III_GC_LOG_DIR": str(rerun.install_root / "logs")}
    result = subprocess.run([str(launcher), "start", "--dry-run"], env=environment, text=True,
                            capture_output=True, check=False)
    assert result.returncode == 0, result.stderr
    assert f"Image tag: {tag}" in result.stdout.splitlines()


def test_chrony_serves_the_aircraft_link_at_low_priority(monkeypatch, tmp_path):
    conf = install_gc.chrony_aircraft_conf()
    assert "allow 10.42.0.0/24\n" in conf and "local stratum 10 orphan\n" in conf
    conf_dir = tmp_path / "etc" / "chrony" / "conf.d"
    assert install_gc.chrony_state(conf_dir)[0] == "unavailable"
    conf_dir.mkdir(parents=True)
    assert install_gc.chrony_state(conf_dir) == ("write", f"{conf_dir / 'iii-aircraft-link.conf'} missing")
    commands = []
    monkeypatch.setattr(install_gc, "_run", lambda command, **kwargs: commands.append(command)
                        or subprocess.CompletedProcess(command, 0, "", ""))
    staging = tmp_path / "staging"
    staging.mkdir()
    installed = install_gc.configure_chrony(staging, conf_dir)
    assert commands == [
        ["sudo", "install", "-m", "0644", str(staging / "iii-aircraft-link.conf"), installed],
        ["sudo", "systemctl", "restart", "chrony.service"],
    ]
    assert (staging / "iii-aircraft-link.conf").read_text() == conf
    (conf_dir / "iii-aircraft-link.conf").write_text(conf)
    assert install_gc.chrony_state(conf_dir)[0] == "current"
    (conf_dir / "iii-aircraft-link.conf").write_text("allow all\n")
    assert install_gc.chrony_state(conf_dir)[1].endswith("outdated")


def test_the_install_configures_chrony_last_and_never_fails_on_it(monkeypatch, tmp_path):
    root = _repo(tmp_path)
    asset = tmp_path / "qgc.AppImage"
    asset.write_bytes(b"test pinned AppImage")
    _configure(monkeypatch, tmp_path, root, asset)
    monkeypatch.setattr(install_gc, "check_prerequisites", lambda: None)
    conf_dir = tmp_path / "chrony" / "conf.d"
    conf_dir.mkdir(parents=True)
    monkeypatch.setattr(install_gc, "CHRONY_CONF_DIR", conf_dir)
    commands = _fake_run(monkeypatch)

    assert install_gc.install("dev", dry_run=True)["steps"]["aircraft-time"].startswith("write and restart chrony")
    plan = install_gc.install("dev", qgc_asset=asset)
    assert plan["steps"]["aircraft-time"] == "updated"
    privileged = [command for command, _environment in commands if command[:1] == ["sudo"]]
    assert privileged[-1] == ["sudo", "systemctl", "restart", "chrony.service"]

    # sudo refused: the install still completes, the step says why.
    def refuse(command, *, check=True, environment=None):
        if command[:1] == ["sudo"]:
            raise install_gc.InstallError("command failed (1): sudo install ...")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(install_gc, "_run", refuse)
    monkeypatch.setattr(install_gc, "venv_problem", lambda path: None)
    monkeypatch.setattr(install_gc, "_check_venv", lambda path: True)
    plan = install_gc.install("dev", qgc_asset=asset, chrony=True)
    assert plan["steps"]["aircraft-time"] == "skipped"
    assert install_gc.install("dev", dry_run=True, chrony=False)["steps"]["aircraft-time"] == "skipped (--skip-chrony)"
    assert install_gc.build_parser().parse_args(["--profile", "dev", "--skip-chrony"]).skip_chrony is True
