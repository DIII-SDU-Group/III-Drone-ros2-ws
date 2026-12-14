from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess


ROOT = Path(__file__).resolve().parents[2]
LOCK_SCRIPTS = (
    "update_submodule_lock.sh",
    "verify_submodule_lock.sh",
    "submodule_lock_inventory.sh",
)


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def test_lock_scripts_use_checked_out_submodule_head(tmp_path: Path) -> None:
    child = tmp_path / "child"
    child.mkdir()
    _git(child, "init", "-q")
    _git(child, "config", "user.name", "III Test")
    _git(child, "config", "user.email", "iii-test@example.invalid")
    (child / "value.txt").write_text("one\n", encoding="utf-8")
    _git(child, "add", "value.txt")
    _git(child, "commit", "-qm", "one")
    first = _git(child, "rev-parse", "HEAD")

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _git(workspace, "init", "-q")
    _git(workspace, "config", "user.name", "III Test")
    _git(workspace, "config", "user.email", "iii-test@example.invalid")
    subprocess.run(
        [
            "git",
            "-c",
            "protocol.file.allow=always",
            "submodule",
            "add",
            "-q",
            str(child),
            "modules/child",
        ],
        cwd=workspace,
        check=True,
    )
    _git(workspace, "commit", "-qam", "add child")

    scripts = workspace / "scripts/git"
    scripts.mkdir(parents=True)
    (workspace / "deps").mkdir()
    for name in LOCK_SCRIPTS:
        shutil.copy2(ROOT / "scripts/git" / name, scripts / name)
    _git(workspace, "add", "scripts")
    _git(workspace, "commit", "-qm", "add lock scripts")

    checkout = workspace / "modules/child"
    _git(checkout, "config", "user.name", "III Test")
    _git(checkout, "config", "user.email", "iii-test@example.invalid")
    (checkout / "value.txt").write_text("two\n", encoding="utf-8")
    _git(checkout, "add", "value.txt")
    _git(checkout, "commit", "-qm", "two")
    second = _git(checkout, "rev-parse", "HEAD")
    assert first != second
    assert _git(workspace, "ls-files", "-s", "modules/child").split()[1] == first

    subprocess.run([scripts / "update_submodule_lock.sh"], cwd=workspace, check=True)
    lock = (workspace / "deps/submodule-lock.txt").read_text(encoding="utf-8")
    assert f"modules/child {second}" in lock
    subprocess.run([scripts / "verify_submodule_lock.sh"], cwd=workspace, check=True)


def test_fresh_lock_check_rejects_unpublished_gitlink(tmp_path: Path) -> None:
    child = tmp_path / "child"
    child.mkdir()
    _git(child, "init", "-q")
    _git(child, "config", "user.name", "III Test")
    _git(child, "config", "user.email", "iii-test@example.invalid")
    (child / "value.txt").write_text("one\n", encoding="utf-8")
    _git(child, "add", "value.txt")
    _git(child, "commit", "-qm", "one")

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _git(workspace, "init", "-q")
    _git(workspace, "config", "user.name", "III Test")
    _git(workspace, "config", "user.email", "iii-test@example.invalid")
    subprocess.run(
        [
            "git",
            "-c",
            "protocol.file.allow=always",
            "submodule",
            "add",
            "-q",
            str(child),
            "modules/child",
        ],
        cwd=workspace,
        check=True,
    )
    _git(workspace, "commit", "-qam", "add child")

    scripts = workspace / "scripts/git"
    scripts.mkdir(parents=True)
    (workspace / "deps").mkdir()
    for name in LOCK_SCRIPTS:
        shutil.copy2(ROOT / "scripts/git" / name, scripts / name)
    _git(workspace, "add", "scripts")
    _git(workspace, "commit", "-qm", "add lock scripts")

    checkout = workspace / "modules/child"
    _git(checkout, "config", "user.name", "III Test")
    _git(checkout, "config", "user.email", "iii-test@example.invalid")
    (checkout / "value.txt").write_text("two\n", encoding="utf-8")
    _git(checkout, "add", "value.txt")
    _git(checkout, "commit", "-qm", "two")
    unpublished = _git(checkout, "rev-parse", "HEAD")
    _git(workspace, "add", "modules/child")
    _git(workspace, "commit", "-qm", "pin unpublished child")
    subprocess.run([scripts / "update_submodule_lock.sh"], cwd=workspace, check=True)
    _git(workspace, "add", "deps/submodule-lock.txt")
    _git(workspace, "commit", "-qm", "lock unpublished child")

    file_protocol_env = {**os.environ, "GIT_ALLOW_PROTOCOL": "file"}
    failed = subprocess.run(
        [scripts / "verify_submodule_lock.sh", "--fresh"],
        cwd=workspace,
        text=True,
        capture_output=True,
        env=file_protocol_env,
    )
    assert failed.returncode != 0
    assert "did not contain" in failed.stderr

    subprocess.run(
        ["git", "push", "origin", f"{unpublished}:refs/heads/locked-test"],
        cwd=checkout,
        check=True,
        env=file_protocol_env,
    )
    subprocess.run(
        [scripts / "verify_submodule_lock.sh", "--fresh"],
        cwd=workspace,
        check=True,
        env=file_protocol_env,
    )


FILE_GIT = ("git", "-c", "protocol.file.allow=always")


def _repo(path: Path, content: str) -> str:
    path.mkdir()
    _git(path, "init", "-q")
    _git(path, "config", "user.name", "III Test")
    _git(path, "config", "user.email", "iii-test@example.invalid")
    (path / "value.txt").write_text(content, encoding="utf-8")
    _git(path, "add", "value.txt")
    _git(path, "commit", "-qm", content.strip())
    return _git(path, "rev-parse", "HEAD")


def _nested_workspace(tmp_path: Path) -> tuple[Path, Path, dict[str, str]]:
    """workspace -> modules/child -> deps/grand, all initialized and locked."""
    grand = tmp_path / "grand"
    _repo(grand, "grand\n")
    child = tmp_path / "child"
    _repo(child, "child\n")
    subprocess.run([*FILE_GIT, "submodule", "add", "-q", str(grand), "deps/grand"], cwd=child, check=True)
    _git(child, "commit", "-qm", "add grand")

    workspace = tmp_path / "workspace"
    _repo(workspace, "workspace\n")
    subprocess.run([*FILE_GIT, "submodule", "add", "-q", str(child), "modules/child"], cwd=workspace, check=True)
    subprocess.run([*FILE_GIT, "submodule", "update", "-q", "--init", "--recursive"], cwd=workspace, check=True)
    scripts = workspace / "scripts/git"
    scripts.mkdir(parents=True)
    (workspace / "deps").mkdir()
    for name in LOCK_SCRIPTS:
        shutil.copy2(ROOT / "scripts/git" / name, scripts / name)
    subprocess.run([scripts / "update_submodule_lock.sh"], cwd=workspace, check=True)
    _git(workspace, "add", "-A")
    _git(workspace, "commit", "-qm", "add child, scripts and lock")
    shas = {
        "modules/child": _git(workspace / "modules/child", "rev-parse", "HEAD"),
        "modules/child/deps/grand": _git(workspace / "modules/child/deps/grand", "rev-parse", "HEAD"),
    }
    return workspace, scripts, shas


def _lock_lines(workspace: Path) -> list[str]:
    text = (workspace / "deps/submodule-lock.txt").read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line and not line.startswith("#")]


def test_an_uninitialized_submodule_keeps_its_gitlink_and_nested_lock_lines(tmp_path: Path) -> None:
    workspace, scripts, shas = _nested_workspace(tmp_path)
    expected = [f"{path} {sha}" for path, sha in sorted(shas.items())]
    assert _lock_lines(workspace) == expected

    _git(workspace, "submodule", "deinit", "-q", "-f", "modules/child")
    updated = subprocess.run(
        [scripts / "update_submodule_lock.sh"], cwd=workspace, check=True, capture_output=True, text=True
    )
    assert _lock_lines(workspace) == expected
    assert "locked at their gitlink commit: modules/child" in updated.stdout
    assert "1 line(s)" in updated.stdout

    verified = subprocess.run(
        [scripts / "verify_submodule_lock.sh"], cwd=workspace, check=True, capture_output=True, text=True
    )
    assert "passed" in verified.stdout
    assert "1 nested line(s) below them NOT verified" in verified.stderr


def test_a_moved_pin_of_an_uninitialized_submodule_with_nested_lines_is_refused(tmp_path: Path) -> None:
    workspace, scripts, shas = _nested_workspace(tmp_path)
    child = workspace / "modules/child"
    _git(child, "config", "user.name", "III Test")
    _git(child, "config", "user.email", "iii-test@example.invalid")
    (child / "value.txt").write_text("child two\n", encoding="utf-8")
    _git(child, "commit", "-qam", "child two")
    moved = _git(child, "rev-parse", "HEAD")
    _git(workspace, "add", "modules/child")
    _git(workspace, "commit", "-qm", "move the child pin")
    _git(workspace, "submodule", "deinit", "-q", "-f", "modules/child")
    before = (workspace / "deps/submodule-lock.txt").read_text(encoding="utf-8")

    refused = subprocess.run(
        [scripts / "update_submodule_lock.sh"], cwd=workspace, capture_output=True, text=True
    )
    assert refused.returncode != 0
    assert "refusing to update" in refused.stderr
    assert f"modules/child is not initialized and its gitlink pins {moved}" in refused.stderr
    assert "git submodule update --init --recursive -- modules/child" in refused.stderr
    assert (workspace / "deps/submodule-lock.txt").read_text(encoding="utf-8") == before

    failed = subprocess.run([scripts / "verify_submodule_lock.sh"], cwd=workspace, capture_output=True, text=True)
    assert failed.returncode != 0
    assert "Problem: modules/child is not initialized" in failed.stderr


def test_an_uninitialized_submodule_inside_an_initialized_one_is_locked_at_its_gitlink(tmp_path: Path) -> None:
    workspace, scripts, shas = _nested_workspace(tmp_path)
    child = workspace / "modules/child"
    _git(child, "submodule", "deinit", "-q", "-f", "deps/grand")

    subprocess.run([scripts / "update_submodule_lock.sh"], cwd=workspace, check=True, capture_output=True)
    assert _lock_lines(workspace) == [f"{path} {sha}" for path, sha in sorted(shas.items())]
    subprocess.run([scripts / "verify_submodule_lock.sh"], cwd=workspace, check=True, capture_output=True)

    # A stale lock is still caught for the uninitialized one.
    lock = workspace / "deps/submodule-lock.txt"
    lock.write_text(lock.read_text(encoding="utf-8").replace(shas["modules/child/deps/grand"], "0" * 40), encoding="utf-8")
    failed = subprocess.run([scripts / "verify_submodule_lock.sh"], cwd=workspace, capture_output=True, text=True)
    assert failed.returncode != 0 and "FAILED" in failed.stderr
