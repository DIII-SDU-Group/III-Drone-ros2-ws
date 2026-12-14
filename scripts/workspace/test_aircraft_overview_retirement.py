"""Provisioning retires pre-v3 overview files (deployment/ansible filesystem role).

Field 2026-12-14: a pre-v3 ``overviews/powerline_overview.yaml`` at the old
shared location gave a WARN at every start. Provisioning moves such files to
``overviews/retired/<name>.pre-v3.yaml`` (never deletes) and nothing else.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import yaml


ROOT = Path(__file__).resolve().parents[2]
TASKS = yaml.safe_load((ROOT / "deployment/ansible/roles/filesystem/tasks/main.yml").read_text(encoding="utf-8"))


def _retire_script() -> str:
    task = next(task for task in TASKS if "Retire pre-v3 overview" in task["name"])
    return task["ansible.builtin.shell"]


def _run(root: Path) -> str:
    result = subprocess.run(["/bin/sh", "-c", _retire_script()], env={**os.environ, "III_OVERVIEW_ROOT": str(root)},
                            capture_output=True, text=True, check=True)
    return result.stdout


def test_provisioning_moves_only_the_legacy_files(tmp_path):
    root = tmp_path / "overviews"
    (root / "real").mkdir(parents=True)
    (root / "powerline_overview.yaml").write_text("legacy powerline\n")
    (root / "real" / "powerline_overview.yaml").write_text("current\n")
    (root / "real" / "pylon_overview.yaml").write_text("current pylons\n")
    (root / "notes.yaml").write_text("keep\n")

    out = _run(root)

    assert (root / "retired" / "powerline_overview.pre-v3.yaml").read_text() == "legacy powerline\n"
    assert not (root / "powerline_overview.yaml").exists()
    assert (root / "real" / "powerline_overview.yaml").read_text() == "current\n"
    assert (root / "real" / "pylon_overview.yaml").read_text() == "current pylons\n"
    assert (root / "notes.yaml").read_text() == "keep\n"
    assert not (root / "retired" / "pylon_overview.pre-v3.yaml").exists()
    assert "powerline_overview.yaml" in out

    # Idempotent: nothing left to move, nothing reported (no change).
    assert _run(root) == ""


def test_an_earlier_retired_copy_is_kept(tmp_path):
    root = tmp_path / "overviews"
    (root / "retired").mkdir(parents=True)
    (root / "retired" / "pylon_overview.pre-v3.yaml").write_text("earlier\n")
    (root / "pylon_overview.yaml").write_text("later\n")

    _run(root)

    assert (root / "retired" / "pylon_overview.pre-v3.yaml").read_text() == "earlier\n"
    assert (root / "retired" / "pylon_overview.pre-v3.1.yaml").read_text() == "later\n"


def test_a_missing_overview_root_is_no_error(tmp_path):
    assert _run(tmp_path / "absent") == ""
