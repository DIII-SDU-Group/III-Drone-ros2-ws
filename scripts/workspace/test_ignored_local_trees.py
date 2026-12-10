"""Local and generated trees are ignored, so they are never dirty paths.

The software stamp (``iii_drone_contracts.software_version``) counts every
untracked file Git does not ignore; a checkout still holding the old
cross-compilation workspace's sources, pre-flight-data bags or analysis data
must not turn them into thousands of dirty paths. The Docker build context
leaves them out too.
"""

import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
LOCAL_TREES = (
    "deployment/build",
    "cc_ws/build",
    "cc_ws/install",
    "cc_ws/log",
    "cc_ws/src",
    "cc_ws/setup",
    "data_analysis",
    "rosbags",
)
# What Dockerfile.cc copies from cc_ws: never ignored.
CC_WS_TRACKED = ("cc_ws/arm64-toolchain.cmake", "cc_ws/ros-snapshot-builder.asc", "cc_ws/run-target-emulated.sh")


def _ignored(path: str) -> bool:
    result = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "check-ignore", "--quiet", "--no-index", path],
        capture_output=True,
        check=False,
    )
    assert result.returncode in (0, 1), result.stderr
    return result.returncode == 0


@pytest.mark.parametrize("tree", LOCAL_TREES)
def test_a_local_tree_is_ignored_by_git(tree):
    assert _ignored(f"{tree}/some/file")


@pytest.mark.parametrize("path", CC_WS_TRACKED)
def test_the_cross_builder_inputs_stay_tracked(path):
    assert (REPO_ROOT / path).is_file()
    assert not _ignored(path)


@pytest.mark.parametrize("package", ["src/III-Drone-Contracts", "tools/III-Drone-CLI"])
def test_a_pip_install_s_build_output_is_ignored(package):
    # install_gc pip-installs these from the checkout; setuptools writes build/.
    if not (REPO_ROOT / package / ".git").exists():
        pytest.skip(f"{package} is not checked out")
    result = subprocess.run(
        ["git", "-C", str(REPO_ROOT / package), "check-ignore", "--quiet", "--no-index", "build/lib/x.py"],
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_the_docker_build_context_leaves_the_local_trees_out():
    entries = {
        line.strip().rstrip("/")
        for line in (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }
    assert set(LOCAL_TREES) <= entries
