#!/usr/bin/env python3
"""Install the checkout-pinned III ground-computer operator stack."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib
import json
import os
from pathlib import Path
import platform
import shutil
import shlex
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Iterable, TextIO


REPO_ROOT = Path(__file__).resolve().parents[1]
PIN_PATH = REPO_ROOT / "deps" / "qgroundcontrol.json"
SNAPSHOT_PATHS = (
    Path("tools/III-Drone-CLI"),
    Path("src/III-Drone-GC"),
    Path("src/III-Drone-Contracts"),
    Path("scripts/workspace/iii_ground_control.sh"),
)
IGNORE_NAMES = {
    ".git",
    ".pytest_cache",
    "__pycache__",
    "build",
    "dist",
    "node_modules",
    "*.egg-info",
    "*.pyc",
}


# `iii deploy dev --build` cross-compiles the Pi runtime in this image
# (scripts/build/cross_compile_arm64.sh). It is built here from the checkout's
# Dockerfile.cc so a ground computer can build and deploy without the
# workstation. Its label records the build inputs, so an unchanged image is
# reused and a changed Dockerfile or toolchain file rebuilds it.
CROSS_BUILDER_IMAGE = "iii-arm64-cross-builder:p1"
CROSS_BUILDER_LABEL = "org.iii.cross-builder.inputs"
# The files the cross-builder image is built from: Dockerfile.cc copies these
# three from cc_ws, whose local leftovers (cc_ws/src, ...) are no input.
CROSS_BUILDER_INPUTS = (
    Path("Dockerfile.cc"),
    Path("entrypoint_cc.sh"),
    Path("cc_ws/arm64-toolchain.cmake"),
    Path("cc_ws/ros-snapshot-builder.asc"),
    Path("cc_ws/run-target-emulated.sh"),
)
# The Dockerfile's sysroot stage runs arm64 commands, which needs QEMU
# registered with the kernel's binfmt_misc on this x86_64 host.
ARM64_BINFMT = Path("/proc/sys/fs/binfmt_misc/qemu-aarch64")
BINFMT_IMAGE = "docker.io/tonistiigi/binfmt:qemu-v10.1.3"


# A rerun skips every step whose recorded fingerprint (install.json "steps")
# still matches its inputs and whose output is present and intact. These are
# the steps --force-step can redo; the prerequisite check, the checkout
# snapshot and the host entry points are cheap and always run.
STEP_QGC = "qgroundcontrol"
STEP_VENV = "venv"
STEP_GUI = "gui-images"
STEP_CROSS = "cross-builder"
FORCEABLE_STEPS = (STEP_QGC, STEP_VENV, STEP_GUI, STEP_CROSS)
STEP_SNAPSHOT = "snapshot"
STEP_HOST = "host-files"
# chrony on this computer serves time to the aircraft on the Ethernet link:
# the Pi has no battery-backed clock and no network in the field
# (docs/flight-data.md "Time base"). The Pi's provisioning (deployment/ansible
# roles/time) takes 10.42.0.1 as a fallback server beside PX4's GPS time.
STEP_CHRONY = "aircraft-time"
CHRONY_CONF_DIR = Path("/etc/chrony/conf.d")
CHRONY_AIRCRAFT_FILE = "iii-aircraft-link.conf"
AIRCRAFT_LINK_SUBNET = "10.42.0.0/24"
# The venv's packages, installed in this order, and the files that decide
# their dependencies: a change to one of these reinstalls the whole venv.
PYTHON_PACKAGES = (Path("src/III-Drone-Contracts"), Path("tools/III-Drone-CLI"))
REQUIREMENT_FILES = (
    "setup.py",
    "setup.cfg",
    "pyproject.toml",
    "requirements.txt",
    "MANIFEST.in",
)


class InstallError(RuntimeError):
    pass


def _run(
    command: list[str],
    *,
    check: bool = True,
    environment: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        command, text=True, capture_output=True, check=False, env=environment
    )
    if check and completed.returncode:
        detail = (completed.stderr or completed.stdout).strip()
        raise InstallError(
            f"command failed ({completed.returncode}): {' '.join(command)}"
            + (f"\n{detail}" if detail else "")
        )
    return completed


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _tree_hash(root: Path) -> tuple[str, list[dict[str, str]]]:
    records = []
    for directory, subdirectories, filenames in os.walk(root):
        subdirectories[:] = [
            name
            for name in subdirectories
            if name
            not in {
                ".git",
                "__pycache__",
                "node_modules",
                "dist",
                "build",
                ".pytest_cache",
            }
            and not name.endswith(".egg-info")
        ]
        for filename in filenames:
            if filename in {".git", ".package-lock.json"} or filename.endswith(".pyc"):
                continue
            path = Path(directory) / filename
            if path.is_file():
                records.append(
                    {"path": path.relative_to(root).as_posix(), "sha256": _sha256(path)}
                )
    records.sort(key=lambda record: record["path"])
    encoded = json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest(), records


def _ignore(_directory: str, names: list[str]) -> set[str]:
    ignored = set()
    for name in names:
        if name in IGNORE_NAMES or name.endswith(".egg-info") or name.endswith(".pyc"):
            ignored.add(name)
    return ignored


def load_pin() -> dict[str, Any]:
    try:
        pin = json.loads(PIN_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InstallError(f"cannot read QGroundControl pin {PIN_PATH}: {exc}") from exc
    required = {"version", "url", "sha256", "size", "architecture", "source_commit"}
    if not required.issubset(pin):
        raise InstallError(
            f"QGroundControl pin is missing keys: {sorted(required - pin.keys())}"
        )
    if pin["architecture"] != "x86_64" or pin["size"] <= 0:
        raise InstallError(
            "QGroundControl pin must specify a positive x86_64 asset size"
        )
    return pin


def install_root_from_environment(
    environment: dict[str, str] | os._Environ[str]
) -> Path:
    configured = environment.get("III_GC_INSTALL_ROOT")
    if configured:
        return Path(configured).expanduser().resolve()
    data_home_value = environment.get("XDG_DATA_HOME") or str(
        Path.home() / ".local/share"
    )
    data_home = Path(data_home_value)
    return (data_home / "iii" / "gc").expanduser().resolve()


def check_prerequisites() -> None:
    if sys.platform != "linux" or platform.machine().lower() not in {"x86_64", "amd64"}:
        raise InstallError("the standalone GC installer supports Linux x86_64 only")
    if sys.version_info < (3, 10):
        raise InstallError("Python 3.10 or newer is required")
    for relative in (
        Path("tools/III-Drone-CLI/setup.py"),
        Path("src/III-Drone-Contracts/setup.py"),
        *SNAPSHOT_PATHS,
    ):
        if not (REPO_ROOT / relative).exists():
            raise InstallError(
                f"required checkout input is missing: {REPO_ROOT / relative}"
            )
    try:
        importlib.import_module("venv")
    except ImportError as exc:
        raise InstallError("the Python venv module is required") from exc
    for executable in ("git", "docker", "curl", "ssh", "systemctl"):
        if shutil.which(executable) is None:
            raise InstallError(f"required executable is missing: {executable}")
    for command in (
        ["docker", "compose", "version"],
        ["docker", "info"],
        ["systemctl", "--user", "show-environment"],
        ["git", "-C", str(REPO_ROOT), "rev-parse", "--show-toplevel"],
    ):
        _run(command)


def _source_identity() -> dict[str, Any]:
    revision_result = _run(["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"])
    status_result = _run(
        [
            "git",
            "-C",
            str(REPO_ROOT),
            "status",
            "--porcelain=v1",
            "--untracked-files=all",
        ]
    )
    hashes = {}
    for relative in SNAPSHOT_PATHS:
        tree_hash, _records = (
            _tree_hash(REPO_ROOT / relative)
            if (REPO_ROOT / relative).is_dir()
            else (
                _sha256(REPO_ROOT / relative),
                [],
            )
        )
        hashes[relative.as_posix()] = tree_hash
    return {
        "checkout": str(REPO_ROOT),
        "revision": revision_result.stdout.strip(),
        "dirty": bool(status_result.stdout.strip()),
        "status_porcelain": status_result.stdout.splitlines(),
        "content_sha256": hashes,
    }


def _verify_source_identity(expected: dict[str, Any]) -> None:
    if _source_identity() != expected:
        raise InstallError("checkout inputs changed during install; refusing promotion")


def _copy_snapshot(
    destination: Path, expected_identity: dict[str, Any]
) -> dict[str, Any]:
    destination.mkdir(parents=True)
    source_records: dict[str, Any] = {}
    for relative in SNAPSHOT_PATHS:
        source = REPO_ROOT / relative
        target = destination / relative
        if not source.exists():
            raise InstallError(f"snapshot input is missing: {source}")
        if source.is_dir():
            shutil.copytree(source, target, ignore=_ignore)
            tree_hash, records = _tree_hash(target)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            tree_hash, records = _sha256(target), [
                {"path": target.name, "sha256": _sha256(target)}
            ]
        expected_hash = expected_identity["content_sha256"].get(relative.as_posix())
        if tree_hash != expected_hash:
            raise InstallError(
                f"checkout input changed while staging {relative}; refusing promotion"
            )
        source_records[relative.as_posix()] = {"sha256": tree_hash, "files": records}
    manifest = {"files": source_records, **expected_identity}
    (destination / "source-manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return manifest


def _write_text(path: Path, contents: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(contents, encoding="utf-8")
    temporary.chmod(mode)
    os.replace(temporary, path)


def _verify_qgc(asset: Path, pin: dict[str, Any]) -> None:
    actual_size = asset.stat().st_size
    actual_hash = _sha256(asset)
    if actual_size != pin["size"]:
        raise InstallError(
            f"QGroundControl size mismatch: expected {pin['size']}, got {actual_size}"
        )
    if actual_hash.lower() != pin["sha256"].lower():
        raise InstallError(
            f"QGroundControl SHA256 mismatch: expected {pin['sha256']}, got {actual_hash}"
        )


def _download_qgc(
    pin: dict[str, Any], destination: Path, local_asset: Path | None
) -> None:
    if local_asset:
        shutil.copy2(local_asset, destination)
    else:
        _run(
            [
                "curl",
                "--fail",
                "--location",
                "--retry",
                "3",
                pin["url"],
                "--output",
                str(destination),
            ]
        )
    _verify_qgc(destination, pin)
    destination.chmod(0o755)


def _write_qgc_service(path: Path, install_root: Path) -> None:
    appimage = install_root / "qgc" / "QGroundControl.AppImage"
    systemd_path = str(appimage).replace("\\", "\\\\").replace('"', '\\"')
    contents = (
        "[Unit]\n"
        "Description=III pinned host-native QGroundControl\n"
        "After=graphical-session.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        "Environment=APPIMAGE_EXTRACT_AND_RUN=1\n"
        f'ExecStart="{systemd_path}"\n'
        "KillSignal=SIGINT\n"
        "TimeoutStopSec=20\n"
        "Restart=no\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )
    _write_text(path, contents)


LEGACY_CLI_MARKER = "# EASY-INSTALL-ENTRY-SCRIPT: 'iii','console_scripts','iii'"
MANAGED_CLI_MARKER = "# managed by III GC installer"


def _classify_cli(path: Path, expected_target: Path) -> str:
    if not path.exists() and not path.is_symlink():
        return "absent"
    if path.is_symlink() and path.resolve(strict=False) == expected_target.resolve(
        strict=False
    ):
        return "managed"
    if path.is_file():
        contents = path.read_text(encoding="utf-8", errors="replace")
        if contents.startswith("#!/") and MANAGED_CLI_MARKER in contents:
            return "managed"
        if (
            contents.startswith("#!/usr/bin/python3\n")
            and LEGACY_CLI_MARKER in contents
            and "__requires__ = 'iii'" in contents
            and "load_entry_point('iii', 'console_scripts', 'iii')" in contents
        ):
            return "legacy"
    raise InstallError(f"refusing to replace an existing unmanaged path: {path}")


def _unit_lines(contents: str) -> dict[str, str]:
    return {
        key: value
        for line in contents.splitlines()
        if "=" in line and not line.lstrip().startswith("#")
        for key, value in [line.split("=", 1)]
    }


def _classify_unit(path: Path, install_root: Path, home: Path) -> str:
    if not path.exists() and not path.is_symlink():
        return "absent"
    values = _unit_lines(path.read_text(encoding="utf-8"))
    new_exec = values.get("ExecStart", "").strip().strip('"')
    if (
        values.get("Description") == "III pinned host-native QGroundControl"
        and values.get("ExecStart")
        == f'"{install_root / "qgc/QGroundControl.AppImage"}"'
    ) or (
        values.get("Description") == "III pinned QGroundControl"
        and new_exec == str(install_root / "qgc/QGroundControl.AppImage")
    ):
        return "managed"

    old_root = home / ".local/share/iii"
    old_qgc = old_root / "gc-applications/qgc/current/QGroundControl.AppImage"
    old_runtime = old_root / "gc-runtime/venv/bin/iii"
    expected_legacy = {
        "Description": "III pinned host-native QGroundControl",
        "ConditionPathIsExecutable": str(old_qgc),
        "Environment": "APPIMAGE_EXTRACT_AND_RUN=1",
        "ExecStart": str(old_qgc),
        "ExecStartPre": f"{old_runtime} qgc status --require-selected --output=json",
        "ExecStopPost": f"{old_root}/gc-runtime/venv/bin/iii-qgc-config-clean-exit",
    }
    if all(values.get(key) == expected for key, expected in expected_legacy.items()):
        return "legacy"
    raise InstallError(f"refusing to replace an existing unmanaged unit: {path}")


def _cli_wrapper(install_root: Path, profile: str) -> str:
    cli = install_root / "venv/bin/iii"
    return (
        "#!/bin/sh\n"
        f"{MANAGED_CLI_MARKER}\n"
        "unset PYTHONPATH\n"
        f"export III_GC_INSTALL_ROOT={shlex.quote(str(install_root))}\n"
        f"export III_GC_INSTALL_PROFILE={shlex.quote(profile)}\n"
        f'exec {shlex.quote(str(cli))} "$@"\n'
    )


def _write_cli_wrapper(path: Path, install_root: Path, profile: str) -> None:
    _write_text(path, _cli_wrapper(install_root, profile), mode=0o755)


def _capture_path(path: Path, destination: Path) -> bool:
    if not path.exists() and not path.is_symlink():
        return False
    if path.is_symlink():
        destination.symlink_to(os.readlink(path))
    else:
        shutil.copy2(path, destination)
    return True


def _restore_path(path: Path, saved_path: Path, existed: bool) -> None:
    if path.exists() or path.is_symlink():
        path.unlink()
    if existed:
        os.replace(saved_path, path)


def _preserve_legacy_files(
    *, cli_path: Path, unit_path: Path, cli_kind: str, unit_kind: str, home: Path
) -> Path | None:
    legacy_files = {}
    if cli_kind == "legacy":
        legacy_files["iii"] = cli_path
    if unit_kind == "legacy":
        legacy_files["iii-qgc.service"] = unit_path
    if not legacy_files:
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    backup = home / ".local/share/iii/gc-migration-backups" / stamp
    backup.mkdir(parents=True, exist_ok=False)
    records = {}
    for name, source in legacy_files.items():
        destination = backup / name
        shutil.copy2(source, destination)
        records[name] = {"original_path": str(source), "sha256": _sha256(destination)}
    (backup / "backup.json").write_text(
        json.dumps(
            {"schema": "iii.gc-legacy-backup/v1", "files": records},
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    return backup


def _prepare_venv(venv_path: Path, cli_source: Path, contracts_source: Path) -> None:
    _run([sys.executable, "-m", "venv", str(venv_path)])
    python = venv_path / "bin" / "python"
    _run([str(python), "-m", "pip", "install", str(contracts_source), str(cli_source)])
    _run([str(venv_path / "bin" / "iii"), "--help"])


def _rebase_venv(venv_path: Path, staged_root: Path, install_root: Path) -> None:
    """Replace staging paths in generated venv metadata and launch scripts."""

    old = str(staged_root).encode()
    new = str(install_root).encode()
    for path in venv_path.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        contents = path.read_bytes()
        if b"\0" not in contents and old in contents:
            path.write_bytes(contents.replace(old, new))


def cross_builder_inputs_hash() -> str:
    """One hash over every file the cross-builder image is built from."""

    digest = hashlib.sha256()
    for relative in CROSS_BUILDER_INPUTS:
        source = REPO_ROOT / relative
        if not source.exists():
            raise InstallError(f"cross-builder input is missing: {source}")
        files = (
            sorted(path for path in source.rglob("*") if path.is_file())
            if source.is_dir()
            else [source]
        )
        for path in files:
            digest.update(path.relative_to(REPO_ROOT).as_posix().encode() + b"\0")
            digest.update(_sha256(path).encode() + b"\n")
    return digest.hexdigest()


def cross_builder_state(inputs_hash: str) -> str:
    """current, outdated or missing: the local cross-builder image versus the checkout."""

    try:
        completed = _run(
            [
                "docker",
                "image",
                "inspect",
                "--format",
                f'{{{{index .Config.Labels "{CROSS_BUILDER_LABEL}"}}}}',
                CROSS_BUILDER_IMAGE,
            ],
            check=False,
        )
    except OSError:
        # No Docker: the prerequisite check reports it before anything is built.
        return "missing"
    if completed.returncode:
        return "missing"
    return "current" if completed.stdout.strip() == inputs_hash else "outdated"


def arm64_emulation_registered() -> bool:
    try:
        return ARM64_BINFMT.read_text(encoding="utf-8").splitlines()[0].strip() == "enabled"
    except (OSError, IndexError):
        return False


def _build_cross_builder(inputs_hash: str, *, register_emulation: bool) -> None:
    _run(["docker", "buildx", "version"])
    if not arm64_emulation_registered():
        if not register_emulation:
            raise InstallError(
                "building the ARM64 cross-builder image needs QEMU arm64 emulation, "
                f"which is not registered ({ARM64_BINFMT} is missing). Rerun with "
                "--register-arm64-emulation to register it (a privileged Docker "
                f"container, {BINFMT_IMAGE}; it lasts until the next reboot), or "
                "install qemu-user-static and binfmt-support with apt. "
                "--skip-cross-builder installs without the image."
            )
        print(f"Registering QEMU arm64 emulation with {BINFMT_IMAGE}", file=sys.stderr)
        _run(["docker", "run", "--privileged", "--rm", BINFMT_IMAGE, "--install", "arm64"])
        if not arm64_emulation_registered():
            raise InstallError(f"QEMU arm64 emulation is still not registered ({ARM64_BINFMT})")
    # Streamed, not captured: the first build downloads the base images and the
    # Pi sysroot packages and takes a while.
    completed = subprocess.run(
        [
            "docker",
            "buildx",
            "build",
            "-f",
            str(REPO_ROOT / "Dockerfile.cc"),
            "--target",
            "cross-compiler",
            "-t",
            CROSS_BUILDER_IMAGE,
            "--label",
            f"{CROSS_BUILDER_LABEL}={inputs_hash}",
            "--load",
            str(REPO_ROOT),
        ],
        check=False,
        stdout=sys.stderr,
        stderr=sys.stderr,
    )
    if completed.returncode:
        raise InstallError(
            f"the ARM64 cross-builder image build failed ({completed.returncode}); "
            "the previous install is unchanged"
        )


def gui_image_tag(profile: str) -> str:
    """The tag of the GUI images an install builds (``III_GC_IMAGE_TAG``).

    The only source of the tag: install.json records it as ``gui_image_tag``
    and the installed launcher (iii_ground_control.sh, ``iii gc``) starts
    Compose with it, so a restart runs the images the last install built.
    """

    return profile


def _compose_command(stage_workspace: Path, profile: str) -> tuple[list[str], dict[str, str]]:
    compose_file = stage_workspace / "src/III-Drone-GC/docker-compose.prod.yml"
    base = [
        "docker",
        "compose",
        "-p",
        f"iii-ground-control-{profile}",
        "-f",
        str(compose_file),
    ]
    return base, {**os.environ, "III_GC_IMAGE_TAG": gui_image_tag(profile)}


def _compose_config(stage_workspace: Path, profile: str) -> tuple[str, list[str]]:
    """Validate the Compose file; return its resolved config and image names.

    The resolved config carries every build argument and label the
    environment fills in, so it belongs to the GUI images' fingerprint. The
    staging path is replaced so that the same inputs give the same text.
    """

    base, environment = _compose_command(stage_workspace, profile)
    # Config validation and image build are the entire install-time runtime
    # boundary: never start the browser UI or QGroundControl here.
    _run(base + ["config", "--quiet"], environment=environment)
    rendered = _run(base + ["config", "--format", "json"], environment=environment).stdout
    try:
        services = json.loads(rendered).get("services", {})
        images = sorted(
            {service["image"] for service in services.values() if service.get("image")}
        )
    except (json.JSONDecodeError, AttributeError, TypeError):
        images = []
    return rendered.replace(str(stage_workspace), "<workspace>"), images


def _compose_build(stage_workspace: Path, profile: str) -> None:
    base, environment = _compose_command(stage_workspace, profile)
    _run(base + ["build"], environment=environment)


def _image_ids(images: Iterable[str]) -> dict[str, str]:
    """The local image ID of each tag, or "" when Docker does not have it."""

    ids = {}
    for image in images:
        completed = _run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", image], check=False
        )
        ids[image] = completed.stdout.strip() if completed.returncode == 0 else ""
    return ids


# ------------------------------------------------------------ step fingerprints


def _fingerprint(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def installer_sha256() -> str:
    """A changed installer may install differently: it invalidates its records."""

    return _sha256(Path(__file__).resolve())


def previous_install(install_root: Path) -> dict[str, Any]:
    """The step records of the current install, or {} when there are none."""

    try:
        metadata = json.loads((install_root / "install.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(metadata, dict) or metadata.get("schema") != "iii.gc-install/v1":
        return {}
    steps = metadata.get("steps")
    return {
        "profile": metadata.get("profile"),
        "steps": steps if isinstance(steps, dict) else {},
    }


def snapshot_fingerprint(identity: dict[str, Any], profile: str) -> str:
    return _fingerprint(
        {
            "profile": profile,
            "installer": installer_sha256(),
            "sources": identity["content_sha256"],
        }
    )


def venv_fingerprints(identity: dict[str, Any], profile: str) -> dict[str, str]:
    """What decides the venv's dependencies, and the packages' own sources."""

    requirement_files = {}
    for package in PYTHON_PACKAGES:
        for name in REQUIREMENT_FILES:
            path = REPO_ROOT / package / name
            requirement_files[(package / name).as_posix()] = (
                _sha256(path) if path.is_file() else None
            )
    requirements = _fingerprint(
        {
            "profile": profile,
            "installer": installer_sha256(),
            "python": [sys.version, os.path.realpath(sys.executable)],
            "requirement_files": requirement_files,
        }
    )
    sources = _fingerprint(
        {
            package.as_posix(): identity["content_sha256"].get(package.as_posix())
            for package in PYTHON_PACKAGES
        }
    )
    return {"requirements_fingerprint": requirements, "sources_fingerprint": sources}


def gui_images_fingerprint(
    identity: dict[str, Any], profile: str, compose_config: str
) -> str:
    # Every snapshot path, not only the trees the Dockerfiles copy today: the
    # build context is the whole snapshot, and a Compose build of unchanged
    # layers is cheap.
    return _fingerprint(
        {
            "profile": profile,
            "installer": installer_sha256(),
            "compose_config": compose_config,
            "sources": identity["content_sha256"],
        }
    )


def decide(
    *,
    forced: bool,
    record: dict[str, Any] | None,
    fingerprint: str,
    output_problem: str | None,
    key: str = "fingerprint",
) -> tuple[bool, str]:
    """(run, reason): skip only an intact output whose recorded inputs match.

    Anything unknown (no record, an unreadable one, a missing or broken
    output) runs the step.
    """

    if forced:
        return True, "forced"
    if output_problem:
        return True, output_problem
    if not isinstance(record, dict) or not record.get(key):
        return True, "no record of an earlier install"
    if record[key] != fingerprint:
        return True, "inputs changed"
    return False, "up to date"


def qgc_install_state(
    appimage: Path, pin: dict[str, Any], record: dict[str, Any] | None
) -> tuple[bool, str]:
    """(reusable, why) for an installed AppImage against the pin.

    Cheap when the file still has the size and modification time recorded
    with a checksum that matches the pin; otherwise its SHA256 is computed.
    """

    if not appimage.is_file():
        return False, "AppImage missing"
    stat = appimage.stat()
    if stat.st_size != pin["size"]:
        return False, "AppImage size differs from the pin"
    if not os.access(appimage, os.X_OK):
        return False, "AppImage is not executable"
    record = record if isinstance(record, dict) else {}
    if (
        str(record.get("sha256", "")).lower() == pin["sha256"].lower()
        and record.get("version") == pin["version"]
        and record.get("size") == stat.st_size
        and record.get("mtime_ns") == stat.st_mtime_ns
    ):
        return True, "recorded checksum, size and version match the pin"
    if _sha256(appimage).lower() == pin["sha256"].lower():
        return True, "checksum verified against the pin"
    return False, "AppImage checksum differs from the pin"


def _qgc_record(appimage: Path, pin: dict[str, Any]) -> dict[str, Any]:
    stat = appimage.stat()
    return {
        "version": pin["version"],
        "sha256": pin["sha256"].lower(),
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
    }


def _link_or_copy(source: Path, destination: Path) -> None:
    # The AppImage is never written in place, so a hard link into the staged
    # root is safe and costs nothing; another filesystem gets a copy.
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)


def venv_problem(venv_path: Path) -> str | None:
    for relative in ("pyvenv.cfg", "bin/python", "bin/iii"):
        if not (venv_path / relative).exists():
            return f"venv incomplete ({relative} missing)"
    return None


def _refresh_venv_packages(venv_path: Path, sources: Iterable[Path]) -> None:
    """Reinstall the checkout packages only; their dependencies are current.

    Without build isolation, so it needs no index: setuptools is installed
    in the venv as a Contracts dependency.
    """

    python = venv_path / "bin" / "python"
    _run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--force-reinstall",
            "--no-build-isolation",
            *map(str, sources),
        ]
    )


def _check_venv(venv_path: Path) -> bool:
    # Through the staged interpreter: a reused venv's scripts still name the
    # installed one in their shebang until promotion.
    python = venv_path / "bin" / "python"
    completed = _run([str(python), str(venv_path / "bin" / "iii"), "--help"], check=False)
    return completed.returncode == 0


def _file_matches(path: Path, contents: str) -> bool:
    try:
        return path.read_text(encoding="utf-8") == contents
    except (OSError, UnicodeDecodeError):
        return False


# ---------------------------------------------------------------------- progress


def _short_duration(seconds: float) -> str:
    """The CLI's duration style: one decimal below ten seconds."""

    seconds = max(0.0, seconds)
    if seconds < 10:
        return f"{seconds:.1f} s"
    whole = int(round(seconds))
    if whole < 60:
        return f"{whole} s"
    minutes, whole = divmod(whole, 60)
    return f"{minutes} min {whole} s"


class StepProgress:
    """One result line per step ("done (up to date)" or "updated") and a summary."""

    def __init__(
        self,
        labels: dict[str, str],
        *,
        stream: TextIO | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.labels = labels
        self.order = list(labels)
        self.stream = stream if stream is not None else sys.stderr
        self.clock = clock
        self.started = clock()
        self.step_started = self.started
        self.current: str | None = None
        self.results: dict[str, dict[str, Any]] = {}

    def _prefix(self, name: str) -> str:
        width = len(str(len(self.order)))
        index = self.order.index(name) + 1
        return f"[{index:>{width}}/{len(self.order)}] {self.labels[name]}"

    def begin(self, name: str, note: str | None = None) -> None:
        """Mark the start; announce a step that does real work, with why."""

        if self.current != name:
            # A step announced twice (a reuse falling back to a rebuild) keeps
            # its start time.
            self.current = name
            self.step_started = self.clock()
        if note:
            print(f"{self._prefix(name)}: {note} ...", file=self.stream, flush=True)

    def finish(self, name: str, status: str, detail: str = "") -> None:
        seconds = self.clock() - self.step_started
        self.current = None
        self.results[name] = {"status": status, "seconds": round(seconds, 3)}
        if detail:
            self.results[name]["detail"] = detail
        text = "done (up to date)" if status == "up to date" else status
        suffix = f" ({detail})" if detail else ""
        print(
            f"{self._prefix(name)}: {text} in {_short_duration(seconds)}{suffix}",
            file=self.stream,
            flush=True,
        )

    def summary(self) -> str:
        total = self.clock() - self.started
        by_status: dict[str, list[str]] = {}
        for name, result in self.results.items():
            by_status.setdefault(result["status"], []).append(name)
        parts = [f"{len(by_status.get('up to date', []))} up to date"]
        updated = by_status.get("updated", [])
        parts.append(f"{len(updated)} updated" + (f" ({', '.join(updated)})" if updated else ""))
        if by_status.get("skipped"):
            parts.append(f"{len(by_status['skipped'])} skipped ({', '.join(by_status['skipped'])})")
        return f"GC install finished in {_short_duration(total)}: {', '.join(parts)}"


def _promote(staged_root: Path, install_root: Path) -> Path | None:
    backup = install_root.with_name(f".{install_root.name}.previous-{os.getpid()}")
    moved_old = False
    try:
        if install_root.exists():
            os.replace(install_root, backup)
            moved_old = True
        os.replace(staged_root, install_root)
    except BaseException:
        if moved_old and not install_root.exists():
            os.replace(backup, install_root)
        raise
    return backup if moved_old else None


def _verify_managed_install_root(install_root: Path) -> None:
    """Never replace a directory that this installer did not create."""

    if not install_root.exists() and not install_root.is_symlink():
        return
    if install_root.is_symlink() or not install_root.is_dir():
        raise InstallError(
            f"refusing to replace an unmanaged install root: {install_root}"
        )
    manifest = install_root / "install.json"
    try:
        metadata = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InstallError(
            f"refusing to replace an unmanaged install root: {install_root} ({exc})"
        ) from exc
    paths = metadata.get("paths") if isinstance(metadata, dict) else None
    if (
        metadata.get("schema") != "iii.gc-install/v1"
        or not isinstance(paths, dict)
        or paths.get("install_root") != str(install_root)
        or paths.get("cli") != str(install_root / "venv/bin/iii")
        or paths.get("qgc") != str(install_root / "qgc/QGroundControl.AppImage")
    ):
        raise InstallError(
            f"refusing to replace an unmanaged install root: {install_root}"
        )


def chrony_aircraft_conf(subnet: str = AIRCRAFT_LINK_SUBNET) -> str:
    """This computer's chrony settings for the aircraft link (low priority for the Pi)."""

    return (
        "# Managed by III's ground-computer installer (scripts/install_gc.py).\n"
        f"# Serve time to the aircraft on the Ethernet link ({subnet}): the Pi has no\n"
        "# battery-backed clock and, in the field, no other network time source.\n"
        f"allow {subnet}\n"
        "# Low priority: while this computer is not synchronized itself (in the field),\n"
        "# it serves its own clock at stratum 10, so the aircraft prefers any better\n"
        "# source (PX4's GPS time); a synchronized computer serves its real stratum.\n"
        "local stratum 10 orphan\n"
    )


def chrony_state(conf_dir: Path | None = None) -> tuple[str, str]:
    """(``current`` | ``write`` | ``unavailable``, why) of the aircraft-link chrony settings."""

    conf_dir = CHRONY_CONF_DIR if conf_dir is None else conf_dir
    if not conf_dir.is_dir():
        return "unavailable", (
            f"chrony is not installed here ({conf_dir} is missing): install it (apt install chrony) "
            "for the aircraft's fallback time over the Ethernet link"
        )
    path = conf_dir / CHRONY_AIRCRAFT_FILE
    if _file_matches(path, chrony_aircraft_conf()):
        return "current", f"{path} serves {AIRCRAFT_LINK_SUBNET}"
    return "write", f"{path} {'outdated' if path.exists() else 'missing'}"


def configure_chrony(staging_dir: Path, conf_dir: Path | None = None) -> str:
    """Install the aircraft-link settings (sudo) and restart chrony; the installed path."""

    conf_dir = CHRONY_CONF_DIR if conf_dir is None else conf_dir
    staged = staging_dir / CHRONY_AIRCRAFT_FILE
    staged.write_text(chrony_aircraft_conf(), encoding="utf-8")
    path = conf_dir / CHRONY_AIRCRAFT_FILE
    _run(["sudo", "install", "-m", "0644", str(staged), str(path)])
    _run(["sudo", "systemctl", "restart", "chrony.service"])
    return str(path)


STEP_LABELS = {
    "prerequisites": "Prerequisites (Linux x86_64, Docker Compose, Python venv, Git, user systemd)",
    STEP_QGC: "QGroundControl AppImage",
    STEP_SNAPSHOT: "Checkout snapshot (CLI, Contracts, GUI, launcher)",
    STEP_VENV: "CLI venv (CLI and Contracts)",
    STEP_GUI: "GUI images (no services started)",
    STEP_CROSS: f"ARM64 cross-builder image {CROSS_BUILDER_IMAGE}",
    STEP_HOST: "iii entry point and QGroundControl user unit",
    STEP_CHRONY: f"chrony serving the aircraft link ({AIRCRAFT_LINK_SUBNET}, low priority)",
}


def _forced_steps(force: bool, force_steps: Iterable[str]) -> set[str]:
    requested = set(force_steps)
    unknown = requested - set(FORCEABLE_STEPS)
    if unknown:
        raise InstallError(
            f"unknown --force-step {sorted(unknown)}; choose from {list(FORCEABLE_STEPS)}"
        )
    return set(FORCEABLE_STEPS) if force else requested


def install(
    profile: str,
    *,
    dry_run: bool = False,
    qgc_asset: Path | None = None,
    cross_builder: bool = True,
    register_emulation: bool = False,
    force: bool = False,
    force_steps: Iterable[str] = (),
    chrony: bool = True,
) -> dict[str, Any]:
    if profile not in {"dev", "deploy"}:
        raise InstallError("profile must be dev or deploy")
    forced = _forced_steps(force, force_steps)
    pin = load_pin()
    environment = os.environ
    install_root = install_root_from_environment(environment)
    home = Path.home()
    host_cli = home / ".local/bin/iii"
    user_unit = home / ".config/systemd/user/iii-qgc.service"
    installed_qgc = install_root / "qgc/QGroundControl.AppImage"
    installed_venv = install_root / "venv"
    source_identity = _source_identity()
    previous = previous_install(install_root)
    records = previous.get("steps", {})
    plan = {
        "profile": profile,
        "checkout": str(REPO_ROOT),
        "install_root": str(install_root),
        "qgc": str(installed_qgc),
        "cli": str(installed_venv / "bin/iii"),
        "ui_launcher": str(
            install_root / "workspace/scripts/workspace/iii_ground_control.sh"
        ),
        "host_cli": str(host_cli),
        "qgc_service": str(user_unit),
        "qgc_version": pin["version"],
        "revision": source_identity["revision"],
        "dirty_checkout": source_identity["dirty"],
        "image_action": "build only; no containers or GUI processes are started",
    }
    state = "skipped"
    inputs_hash = ""
    if cross_builder:
        inputs_hash = cross_builder_inputs_hash()
        state = cross_builder_state(inputs_hash)
        if STEP_CROSS in forced and state == "current":
            state = "forced"
        plan["cross_builder"] = (
            f"{CROSS_BUILDER_IMAGE} is current"
            if state == "current"
            else f"build {CROSS_BUILDER_IMAGE} ({state})"
        )
    else:
        plan["cross_builder"] = "skipped (--skip-cross-builder)"

    # The decisions that need no staging; the GUI images' needs the staged
    # Compose config and is made during the install.
    qgc_reusable, qgc_why = (
        (False, "forced")
        if STEP_QGC in forced
        else qgc_install_state(installed_qgc, pin, records.get(STEP_QGC))
    )
    venv_prints = venv_fingerprints(source_identity, profile)
    venv_record = records.get(STEP_VENV)
    venv_full, venv_why = decide(
        forced=STEP_VENV in forced,
        record=venv_record,
        fingerprint=venv_prints["requirements_fingerprint"],
        output_problem=venv_problem(installed_venv),
        key="requirements_fingerprint",
    )
    venv_refresh, venv_refresh_why = (
        (False, "")
        if venv_full
        else decide(
            forced=False,
            record=venv_record,
            fingerprint=venv_prints["sources_fingerprint"],
            output_problem=None,
            key="sources_fingerprint",
        )
    )
    if venv_refresh:
        venv_why = "CLI or Contracts sources changed; reinstall the packages only"
    plan["steps"] = {
        STEP_QGC: "up to date" if qgc_reusable else f"acquire ({qgc_why})",
        STEP_VENV: (
            f"rebuild ({venv_why})"
            if venv_full
            else (f"update ({venv_why})" if venv_refresh else "up to date")
        ),
        STEP_GUI: "decided from the staged Compose config",
        STEP_CROSS: plan["cross_builder"],
    }
    chrony_action, chrony_why = chrony_state() if chrony else ("skipped", "--skip-chrony")
    plan["steps"][STEP_CHRONY] = {
        "current": "up to date",
        "write": f"write and restart chrony with sudo ({chrony_why})",
    }.get(chrony_action, f"skipped ({chrony_why})")
    if dry_run:
        return plan

    _verify_managed_install_root(install_root)
    cli_kind = _classify_cli(host_cli, installed_venv / "bin/iii")
    unit_kind = _classify_unit(user_unit, install_root, home)
    progress = StepProgress(STEP_LABELS)
    progress.begin("prerequisites")
    check_prerequisites()
    progress.finish("prerequisites", "checked")
    local_asset = qgc_asset.expanduser().resolve() if qgc_asset else None
    if local_asset and not local_asset.is_file():
        raise InstallError(f"local QGroundControl asset does not exist: {local_asset}")
    install_root.parent.mkdir(parents=True, exist_ok=True)
    staging_parent = Path(
        tempfile.mkdtemp(prefix=f".{install_root.name}.stage-", dir=install_root.parent)
    )
    staged_root = staging_parent / install_root.name
    new_records: dict[str, Any] = {}
    try:
        staged_root.mkdir()
        (staged_root / "qgc").mkdir()
        qgc_path = staged_root / "qgc/QGroundControl.AppImage"
        if qgc_reusable:
            progress.begin(STEP_QGC)
            _link_or_copy(installed_qgc, qgc_path)
            progress.finish(STEP_QGC, "up to date", f"{pin['version']}, {qgc_why}")
        else:
            progress.begin(
                STEP_QGC,
                f"{'copying' if local_asset else 'downloading'} {pin['version']} ({qgc_why})",
            )
            _download_qgc(pin, qgc_path, local_asset)
            progress.finish(STEP_QGC, "updated", f"{pin['version']}, verified against the pin")
        new_records[STEP_QGC] = _qgc_record(qgc_path, pin)
        shutil.copy2(PIN_PATH, staged_root / "qgroundcontrol.json")

        # Always staged from the checkout (a few MB): the snapshot is what the
        # installed CLI, launcher and GUI build are checked against.
        snapshot_print = snapshot_fingerprint(source_identity, profile)
        snapshot_record = records.get(STEP_SNAPSHOT)
        snapshot_changed, snapshot_why = decide(
            forced=False,
            record=snapshot_record,
            fingerprint=snapshot_print,
            output_problem=(
                None
                if (install_root / "workspace/source-manifest.json").is_file()
                else "snapshot missing"
            ),
        )
        progress.begin(STEP_SNAPSHOT)
        _copy_snapshot(staged_root / "workspace", source_identity)
        new_records[STEP_SNAPSHOT] = {"fingerprint": snapshot_print}
        progress.finish(
            STEP_SNAPSHOT,
            "updated" if snapshot_changed else "up to date",
            snapshot_why if snapshot_changed else "",
        )

        staged_venv = staged_root / "venv"
        staged_sources = [staged_root / "workspace" / package for package in PYTHON_PACKAGES]
        venv_status, venv_detail = "up to date", ""
        if not venv_full:
            progress.begin(STEP_VENV, venv_why if venv_refresh else None)
            shutil.copytree(installed_venv, staged_venv, symlinks=True)
            try:
                if venv_refresh:
                    _refresh_venv_packages(staged_venv, staged_sources)
                    venv_status, venv_detail = "updated", "CLI and Contracts reinstalled"
                if not _check_venv(staged_venv):
                    raise InstallError("the reused venv failed `iii --help`")
            except InstallError as reuse_error:
                shutil.rmtree(staged_venv)
                venv_full = True
                venv_why = f"reuse failed, rebuilding: {str(reuse_error).splitlines()[0]}"
        if venv_full:
            progress.begin(STEP_VENV, f"creating the venv and installing packages ({venv_why})")
            _prepare_venv(staged_venv, staged_sources[1], staged_sources[0])
            venv_status, venv_detail = "updated", "venv rebuilt"
        _rebase_venv(staged_venv, staged_root, install_root)
        new_records[STEP_VENV] = dict(venv_prints)
        progress.finish(STEP_VENV, venv_status, venv_detail)

        install_metadata = {
            "schema": "iii.gc-install/v1",
            "profile": profile,
            # The launcher starts Compose with this tag (no other source).
            "gui_image_tag": gui_image_tag(profile),
            "installed_at": datetime.now(timezone.utc).isoformat(),
            "checkout": source_identity,
            "qgroundcontrol": pin,
            "paths": plan,
            "steps": new_records,
        }

        progress.begin(STEP_GUI)
        compose_config, images = _compose_config(staged_root / "workspace", profile)
        gui_print = gui_images_fingerprint(source_identity, profile, compose_config)
        gui_record = records.get(STEP_GUI)
        current_ids = _image_ids(images)
        recorded_ids = gui_record.get("images") if isinstance(gui_record, dict) else None
        gui_problem = None
        if not images:
            gui_problem = "image names unknown"
        elif not all(current_ids.values()):
            gui_problem = "image missing from Docker"
        elif current_ids != recorded_ids:
            gui_problem = "image differs from the one this installer built"
        gui_run, gui_why = decide(
            forced=STEP_GUI in forced,
            record=gui_record,
            fingerprint=gui_print,
            output_problem=gui_problem,
        )
        if gui_run:
            progress.begin(STEP_GUI, f"building ({gui_why})")
            _compose_build(staged_root / "workspace", profile)
            current_ids = _image_ids(images)
        new_records[STEP_GUI] = {"fingerprint": gui_print, "images": current_ids}
        progress.finish(STEP_GUI, "updated" if gui_run else "up to date")

        # Before promotion: a failed image build leaves the previous install.
        if state in {"missing", "outdated", "forced"}:
            progress.begin(
                STEP_CROSS, f"building ({state}) for iii deploy dev --build"
            )
            _build_cross_builder(inputs_hash, register_emulation=register_emulation)
            new_records[STEP_CROSS] = {"fingerprint": inputs_hash}
            progress.finish(STEP_CROSS, "updated")
        elif state == "current":
            progress.begin(STEP_CROSS)
            new_records[STEP_CROSS] = {"fingerprint": inputs_hash}
            progress.finish(STEP_CROSS, "up to date", "image label matches its inputs")
        else:
            progress.begin(STEP_CROSS)
            progress.finish(STEP_CROSS, "skipped", "--skip-cross-builder")
        plan["steps"] = {name: result["status"] for name, result in progress.results.items()}

        (staged_root / "install.json").write_text(
            json.dumps(install_metadata, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

        progress.begin(STEP_HOST)
        staged_unit = staging_parent / "iii-qgc.service"
        _write_qgc_service(staged_unit, install_root)
        staged_cli = staging_parent / "iii"
        _write_cli_wrapper(staged_cli, install_root, profile)
        host_current = _file_matches(
            host_cli, staged_cli.read_text(encoding="utf-8")
        ) and _file_matches(user_unit, staged_unit.read_text(encoding="utf-8"))
        # Detect changes before preserving or preparing any host paths.
        _verify_source_identity(source_identity)
        legacy_backup = _preserve_legacy_files(
            cli_path=host_cli,
            unit_path=user_unit,
            cli_kind=cli_kind,
            unit_kind=unit_kind,
            home=home,
        )
        rollback_cli = staging_parent / "rollback-iii"
        rollback_unit = staging_parent / "rollback-iii-qgc.service"
        old_cli_existed = _capture_path(host_cli, rollback_cli)
        old_unit_existed = _capture_path(user_unit, rollback_unit)
        host_cli.parent.mkdir(parents=True, exist_ok=True)
        user_unit.parent.mkdir(parents=True, exist_ok=True)
        _verify_source_identity(source_identity)
        _verify_managed_install_root(install_root)
        previous_root = _promote(staged_root, install_root)
        try:
            os.replace(staged_cli, host_cli)
            os.replace(staged_unit, user_unit)
            _run(["systemctl", "--user", "daemon-reload"])
        except BaseException as install_error:
            rollback_errors = []

            def rollback(action: Any) -> None:
                try:
                    action()
                except BaseException as rollback_error:
                    rollback_errors.append(str(rollback_error))

            rollback(lambda: _restore_path(host_cli, rollback_cli, old_cli_existed))
            rollback(lambda: _restore_path(user_unit, rollback_unit, old_unit_existed))

            def restore_install_root() -> None:
                if install_root.is_dir():
                    shutil.rmtree(install_root)
                elif install_root.exists() or install_root.is_symlink():
                    install_root.unlink()
                if previous_root is not None and previous_root.exists():
                    os.replace(previous_root, install_root)

            rollback(restore_install_root)
            rollback(lambda: _run(["systemctl", "--user", "daemon-reload"]))
            if rollback_errors:
                raise InstallError(
                    f"install failed ({install_error}); rollback also failed: "
                    + "; ".join(rollback_errors)
                ) from install_error
            raise
        progress.finish(STEP_HOST, "up to date" if host_current else "updated")
        plan["steps"][STEP_HOST] = progress.results[STEP_HOST]["status"]
        # Last, and never failing the install: the aircraft's fallback time.
        progress.begin(STEP_CHRONY, "configuring chrony with sudo" if chrony_action == "write" else None)
        if chrony_action == "current":
            progress.finish(STEP_CHRONY, "up to date", chrony_why)
        elif chrony_action == "write":
            try:
                installed = configure_chrony(staging_parent)
                progress.finish(STEP_CHRONY, "updated", f"{installed} serves {AIRCRAFT_LINK_SUBNET}")
            except (InstallError, OSError) as exc:
                progress.finish(STEP_CHRONY, "skipped", f"failed: {str(exc).splitlines()[0]}")
        else:
            progress.finish(STEP_CHRONY, "skipped", chrony_why)
        plan["steps"][STEP_CHRONY] = progress.results[STEP_CHRONY]["status"]
        if previous_root is not None and previous_root.exists():
            shutil.rmtree(previous_root)
        if legacy_backup is not None:
            print(
                f"Preserved legacy CLI/service files at {legacy_backup}",
                file=sys.stderr,
            )
        print(f"Installed profile={profile} root={install_root}", file=sys.stderr)
        print(progress.summary(), file=sys.stderr)
        return plan
    finally:
        shutil.rmtree(staging_parent, ignore_errors=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True, choices=("dev", "deploy"))
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="show install paths and actions without mutation",
    )
    parser.add_argument(
        "--qgc-asset",
        type=Path,
        help="use a local AppImage and verify it against the pin",
    )
    parser.add_argument(
        "--skip-cross-builder",
        action="store_true",
        help=(
            f"do not build the ARM64 cross-builder image {CROSS_BUILDER_IMAGE} that "
            "iii deploy dev --build needs (for example without internet)"
        ),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="redo every step, even those whose recorded inputs are unchanged",
    )
    parser.add_argument(
        "--force-step",
        action="append",
        default=[],
        choices=FORCEABLE_STEPS,
        metavar="STEP",
        help=(
            "redo this step even when it is up to date (repeatable): "
            + ", ".join(FORCEABLE_STEPS)
        ),
    )
    parser.add_argument(
        "--skip-chrony",
        action="store_true",
        help=(
            f"do not configure chrony to serve time to the aircraft link ({AIRCRAFT_LINK_SUBNET}); "
            "configuring it uses sudo"
        ),
    )
    parser.add_argument(
        "--register-arm64-emulation",
        action="store_true",
        help=(
            "register QEMU arm64 emulation (a privileged Docker container) when the "
            "cross-builder image must be built and it is not registered"
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        plan = install(
            args.profile,
            dry_run=args.dry_run,
            qgc_asset=args.qgc_asset,
            cross_builder=not args.skip_cross_builder,
            register_emulation=args.register_arm64_emulation,
            force=args.force,
            force_steps=args.force_step,
            chrony=not args.skip_chrony,
        )
    except (InstallError, OSError, subprocess.SubprocessError) as exc:
        print(f"GC install failed: {exc}", file=sys.stderr)
        return 2
    print(
        "Ground-computer install plan:"
        if args.dry_run
        else "Ground-computer install complete:"
    )
    for key, value in plan.items():
        if isinstance(value, dict):
            print(f"  {key}:")
            for name, detail in value.items():
                print(f"    {name}: {detail}")
        else:
            print(f"  {key}: {value}")
    if args.dry_run:
        print("  no files, services, Docker images, or GUI processes were changed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
