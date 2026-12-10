"""Workspace script tests: private configuration roots (see the block below)."""


# --- Live configuration roots: isolated and guarded ------------------------
# The same block is in the test conftest of every III package whose tests can
# reach the developer configuration (Configuration, Supervision, Runtime, GC,
# Core, CLI, the workspace's scripts/workspace); keep the copies identical.
#
# Resolving a profile's parameters seeds and reconciles the living sets under
# CONFIG_BASE_DIR and records an operation under III_OPERATIONS_ROOT
# (iii_drone_configuration.schema_utils.seed_runtime_configuration). In the
# devcontainer both point at the main workspace (/home/iii/ws/.config, .iii),
# so tests run from worktrees with other installs reconciled the one shared
# living set back and forth until the main install's startup needed a review
# (2026-12-09). The CLI's operation registry (III_OPERATION_STATE_DIR, else
# WORKSPACE_DIR/.iii/operations) shares that root. Every test gets empty roots
# of its own, and fails if it still writes into the live ones (a path built
# from the checkout or the home).

import os as _live_os
import sys as _live_sys
from pathlib import Path as _LivePath

import pytest as _live_pytest

_LIVE_ROOT_VARIABLES = (
    "CONFIG_BASE_DIR", "III_OPERATIONS_ROOT", "III_TUNING_STATE_ROOT", "III_CONFIGURATION_STATE_ROOT",
    "III_OPERATION_STATE_DIR",
)
_LIVE_WRITE_FLAGS = (
    _live_os.O_WRONLY | _live_os.O_RDWR | _live_os.O_CREAT | _live_os.O_TRUNC | _live_os.O_APPEND
)
# Audit event -> the indices of its arguments that are written.
_LIVE_PATH_EVENTS = {
    "os.mkdir": (0,), "os.remove": (0,), "os.rmdir": (0,), "os.rename": (0, 1), "os.symlink": (1,),
    "os.link": (1,), "os.truncate": (0,), "shutil.rmtree": (0,), "shutil.move": (0, 1),
}


def _live_configuration_roots() -> list[str]:
    """The roots a run on this host would write without isolation."""
    roots = set()
    for name in _LIVE_ROOT_VARIABLES:
        if _live_os.environ.get(name):
            roots.add(_live_os.environ[name])
    workspaces = []
    if _live_os.environ.get("WORKSPACE_DIR"):
        workspaces.append(_live_os.environ["WORKSPACE_DIR"])
    parents = _LivePath(__file__).resolve().parents
    worktrees = [parent for parent in parents if parent.name == ".worktrees"]
    if worktrees:
        workspaces.append(str(worktrees[0].parent))  # the main checkout of this worktree
    else:
        workspaces += [str(parent) for parent in parents if (parent / "setup" / "paths.bash").is_file()][:1]
    for workspace in workspaces:
        roots.update((_live_os.path.join(workspace, ".config"), _live_os.path.join(workspace, ".iii")))
    home = _live_os.path.expanduser("~")
    roots.update((_live_os.path.join(home, ".config", "iii_drone"), _live_os.path.join(home, ".local", "state", "iii")))
    return sorted({_live_os.path.realpath(_live_os.path.expanduser(root)) for root in roots})


_LIVE_ROOTS = _live_configuration_roots()
_LIVE_WRITES: list[str] = []


def _live_write_into(path, roots=None):
    """The live root ``path`` lies in, or None."""
    try:
        if isinstance(path, int):
            return None
        text = _live_os.fsdecode(_live_os.fspath(path))
    except TypeError:
        return None
    resolved = _live_os.path.realpath(_live_os.path.abspath(text))
    for root in _LIVE_ROOTS if roots is None else roots:
        if resolved == root or resolved.startswith(root + _live_os.sep):
            return root
    return None


def _live_audit(event, args):
    if event == "open":
        if len(args) < 3 or not isinstance(args[2], int) or not args[2] & _LIVE_WRITE_FLAGS:
            return
        paths = args[:1]
    elif event in _LIVE_PATH_EVENTS:
        paths = [args[index] for index in _LIVE_PATH_EVENTS[event] if index < len(args)]
    else:
        return
    for path in paths:
        if _live_write_into(path) is not None:
            _LIVE_WRITES.append(f"{event} {path}")


if not getattr(_live_sys, "_iii_live_root_guard", False):
    _live_sys._iii_live_root_guard = True
    _live_sys.addaudithook(_live_audit)


@_live_pytest.fixture(autouse=True)
def _private_configuration_roots(tmp_path_factory, monkeypatch):
    roots = tmp_path_factory.mktemp("iii-roots")
    monkeypatch.setenv("CONFIG_BASE_DIR", str(roots / "config"))
    monkeypatch.setenv("III_OPERATIONS_ROOT", str(roots / "operations"))
    monkeypatch.setenv("III_TUNING_STATE_ROOT", str(roots / "tuning"))
    monkeypatch.setenv("III_OPERATION_STATE_DIR", str(roots / "cli-operations"))
    for name in ("III_CONFIGURATION_STATE_ROOT", "III_SYSTEM_PARAMETER_FILE", "III_DRONE_SCHEMA_FILE"):
        monkeypatch.delenv(name, raising=False)
    del _LIVE_WRITES[:]
    yield roots
    written, _LIVE_WRITES[:] = list(_LIVE_WRITES), []
    if written:
        _live_pytest.fail(
            "the test wrote into the live configuration roots (use a temporary root): "
            + "; ".join(sorted(set(written))[:5]),
            pytrace=False,
        )


# --- Test markers ---------------------------------------------------------------
# scripts/workspace/run_iii_test_suite.sh --fast deselects `slow` (-m "not slow");
# --full runs everything (docs/testing.md).


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: takes a minute or more; the FAST suite skips it, the FULL suite runs it")
    config.addinivalue_line(
        "markers", "timing: judges wall-clock behaviour; the suite runs it last, alone, after the parallel stages"
    )
