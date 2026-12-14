"""scripts/build/clean_stale_interfaces.py: a changed interface file set cleans the package."""
from __future__ import annotations

import importlib.util
import io
import os
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("clean_stale_interfaces", ROOT / "scripts/build/clean_stale_interfaces.py")
csi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(csi)

PACKAGE_XML = textwrap.dedent("""\
    <?xml version="1.0"?>
    <package format="3">
      <name>{name}</name><version>0.0.0</version><description>test</description>
      <maintainer email="test@example.com">test</maintainer><license>MIT</license>
      <buildtool_depend>ament_cmake</buildtool_depend>
      <buildtool_depend>rosidl_default_generators</buildtool_depend>
      <exec_depend>rosidl_default_runtime</exec_depend>
      {group}
      <export><build_type>ament_cmake</build_type></export>
    </package>
""")


def _package(ws: Path, name: str, files: dict[str, str], interface: bool = True, under: str = "src") -> Path:
    package = ws / under / name
    package.mkdir(parents=True)
    group = "<member_of_group>rosidl_interface_packages</member_of_group>" if interface else ""
    (package / "package.xml").write_text(PACKAGE_XML.format(name=name, group=group))
    for relative, content in files.items():
        (package / relative).parent.mkdir(parents=True, exist_ok=True)
        (package / relative).write_text(content)
    return package


def _built(ws: Path, name: str, interfaces: list[str], *, install: bool = True) -> Path:
    """A fake previous build: rosidl's adapter output and an isolated install."""
    build = ws / "build" / name
    for interface in interfaces:
        idl = build / "rosidl_adapter" / name / f"{interface}.idl"
        idl.parent.mkdir(parents=True, exist_ok=True)
        idl.write_text("module {}")
    if install:
        (ws / "install" / name / "lib").mkdir(parents=True)
        (ws / "install" / name / "lib" / f"lib{name}__rosidl_typesupport_c.so").write_text("stale")
    return build


def _check(ws: Path, **kwargs) -> tuple[list[str], str]:
    out = io.StringIO()
    cleaned = csi.check(ws, ["src"], Path("build"), Path("install"), kwargs.pop("merge_install", False),
                        out=out, **kwargs)
    return cleaned, out.getvalue()


def test_only_interface_packages_are_found_and_ignored_trees_are_skipped(tmp_path):
    _package(tmp_path, "a_msgs", {"msg/A.msg": "int32 a\n"})
    _package(tmp_path, "plain_pkg", {}, interface=False)
    ignored = _package(tmp_path, "ignored_msgs", {"msg/I.msg": "int32 i\n"})
    (ignored / "COLCON_IGNORE").write_text("")
    _package(tmp_path, "vendored_msgs", {"msg/V.msg": "int32 v\n"}, under="src/frontend/node_modules")
    assert set(csi.discover_interface_packages([tmp_path / "src"])) == {"a_msgs"}


def test_a_removed_message_cleans_build_and_isolated_install(tmp_path):
    package = _package(tmp_path, "a_msgs", {"msg/Keep.msg": "int32 a\n", "msg/Gone.msg": "int32 b\n",
                                            "srv/Do.srv": "---\n"})
    _built(tmp_path, "a_msgs", ["msg/Keep", "msg/Gone", "srv/Do"])
    _package(tmp_path, "b_msgs", {"msg/B.msg": "int32 b\n"})
    _built(tmp_path, "b_msgs", ["msg/B"])
    assert _check(tmp_path)[0] == []  # first run: up to date, records the sets
    assert (tmp_path / "build/a_msgs" / csi.STAMP).read_text().splitlines() == [
        "msg/Gone.msg", "msg/Keep.msg", "srv/Do.srv"]

    (package / "msg/Gone.msg").unlink()
    cleaned, report = _check(tmp_path)

    assert cleaned == ["a_msgs"]
    assert "removed msg/Gone" in report
    assert not (tmp_path / "build/a_msgs").exists()
    assert not (tmp_path / "install/a_msgs").exists()
    assert (tmp_path / "build/b_msgs").is_dir() and (tmp_path / "install/b_msgs").is_dir()
    assert _check(tmp_path)[0] == []  # never built since: nothing to clean, nothing recorded
    assert not (tmp_path / "build/a_msgs").exists()


def test_an_added_service_cleans_too(tmp_path):
    package = _package(tmp_path, "a_msgs", {"msg/A.msg": "int32 a\n"})
    _built(tmp_path, "a_msgs", ["msg/A"])
    _check(tmp_path)
    (package / "srv/New.srv").parent.mkdir()
    (package / "srv/New.srv").write_text("---\n")
    cleaned, report = _check(tmp_path)
    assert cleaned == ["a_msgs"] and "added srv/New" in report


def test_a_build_from_before_the_record_is_judged_by_rosidls_output(tmp_path):
    # The tree that broke: built with GripperCommandState, which then left the sources.
    _package(tmp_path, "a_msgs", {"msg/Keep.msg": "int32 a\n"})
    _built(tmp_path, "a_msgs", ["msg/Keep", "msg/GripperCommandState"])
    cleaned, report = _check(tmp_path)
    assert cleaned == ["a_msgs"] and "removed msg/GripperCommandState" in report
    assert not (tmp_path / "install/a_msgs").exists()


def test_an_up_to_date_build_from_before_the_record_is_kept(tmp_path):
    _package(tmp_path, "a_msgs", {"msg/Keep.msg": "int32 a\n"})
    _built(tmp_path, "a_msgs", ["msg/Keep"])
    assert _check(tmp_path)[0] == []
    assert (tmp_path / "install/a_msgs").is_dir()
    assert (tmp_path / "build/a_msgs" / csi.STAMP).is_file()


def test_idl_sources_are_never_judged_by_rosidls_adapter_output(tmp_path):
    _package(tmp_path, "a_msgs", {"msg/Native.idl": "module {}", "msg/Keep.msg": "int32 a\n"})
    _built(tmp_path, "a_msgs", ["msg/Keep"])  # the adapter holds only the converted .msg
    assert _check(tmp_path)[0] == []


def test_merged_install_loses_exactly_the_packages_manifest_files(tmp_path):
    package = _package(tmp_path, "a_msgs", {"msg/Keep.msg": "int32 a\n", "msg/Gone.msg": "int32 b\n"})
    build = _built(tmp_path, "a_msgs", ["msg/Keep", "msg/Gone"], install=False)
    install = tmp_path / "install"
    ours = [install / "lib/liba_msgs__rosidl_typesupport_c.so",
            install / "lib/python3.12/site-packages/a_msgs/a_msgs_s__rosidl_typesupport_c.so"]
    theirs = install / "lib/libb_msgs__rosidl_typesupport_c.so"
    for path in [*ours, theirs]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    outside = tmp_path / "elsewhere.so"
    outside.write_text("x")
    # Configured in a container whose install prefix is mounted at `install` here.
    (build / "CMakeCache.txt").write_text("CMAKE_INSTALL_PREFIX:PATH=/home/iii/ws/install\n")
    (build / "install_manifest.txt").write_text("\n".join(
        [f"/home/iii/ws/install/{p.relative_to(install)}" for p in ours] + [str(outside), "/etc/passwd"]))
    _check(tmp_path, merge_install=True)
    (package / "msg/Gone.msg").unlink()

    cleaned, report = _check(tmp_path, merge_install=True)

    assert cleaned == ["a_msgs"] and "and 2 installed path(s)" in report
    assert not any(path.exists() for path in ours)
    assert theirs.exists() and outside.exists()
    assert not build.exists()


def test_dry_run_changes_nothing(tmp_path):
    _package(tmp_path, "a_msgs", {"msg/Keep.msg": "int32 a\n"})
    build = _built(tmp_path, "a_msgs", ["msg/Keep", "msg/Gone"])
    cleaned, report = _check(tmp_path, dry_run=True)
    assert cleaned == ["a_msgs"] and "would clean" in report
    assert build.is_dir() and (tmp_path / "install/a_msgs").is_dir() and not (build / csi.STAMP).exists()


def test_the_build_paths_run_the_check_before_they_build():
    for script, before in (
        ("scripts/workspace/run_iii_test_suite.sh", "run_stage build"),
        (".devcontainer/post_start.sh", "COLCON_HOME=/home/iii/ws colcon build"),
        ("scripts/build/cross_compile_arm64.sh", "docker run"),
    ):
        text = (ROOT / script).read_text()
        assert "scripts/build/clean_stale_interfaces.py" in text, script
        assert text.index("scripts/build/clean_stale_interfaces.py") < text.index(before), script
    cross = (ROOT / "scripts/build/cross_compile_arm64.sh").read_text()
    call = cross[cross.index("scripts/build/clean_stale_interfaces.py"):].split("\n\n")[0]
    assert "--merge-install" in call and "${output_dir}/build" in call and "${output_dir}/install" in call


# ----------------------------------------------------------- the real failure
def _ros_build_tools() -> bool:
    return bool(shutil.which("colcon")) and Path("/opt/ros/jazzy/share/rosidl_default_generators").is_dir()


@pytest.mark.slow
@pytest.mark.skipif(not _ros_build_tools(), reason="needs colcon and ROS Jazzy's rosidl")
def test_a_removed_message_breaks_an_incremental_build_and_the_check_repairs_it(tmp_path):
    package = _package(tmp_path, "n51_stale_msgs", {"msg/Keep.msg": "int32 a\n", "msg/Gone.msg": "int32 b\n"})

    def cmake(interfaces: str) -> None:
        (package / "CMakeLists.txt").write_text(textwrap.dedent(f"""\
            cmake_minimum_required(VERSION 3.8)
            project(n51_stale_msgs)
            find_package(ament_cmake REQUIRED)
            find_package(rosidl_default_generators REQUIRED)
            rosidl_generate_interfaces(${{PROJECT_NAME}} {interfaces})
            ament_package()
            """))

    env = {k: v for k, v in os.environ.items() if not k.startswith(("AMENT_", "COLCON_", "CMAKE_PREFIX"))}

    def shell(command: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", "-c", f"source /opt/ros/jazzy/setup.bash && {command}"], cwd=tmp_path,
                              env=env, capture_output=True, text=True, timeout=600)

    def build() -> None:
        result = shell("colcon build --base-paths src --event-handlers console_direct-")
        assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-3000:]

    load_type_support = ("source install/setup.bash && python3 -c 'from n51_stale_msgs.msg import Keep; "
                         "from rclpy.serialization import serialize_message; serialize_message(Keep())'")
    cmake('"msg/Keep.msg" "msg/Gone.msg"')
    build()
    assert shell(load_type_support).returncode == 0

    (package / "msg/Gone.msg").unlink()
    cmake('"msg/Keep.msg"')
    build()  # incremental, as everyone's next build
    broken = shell(load_type_support)
    assert broken.returncode != 0 and "rosidl_typesupport_c" in broken.stderr  # the failure, reproduced

    cleaned, _report = _check(tmp_path)
    assert cleaned == ["n51_stale_msgs"]
    build()
    repaired = shell(load_type_support)
    assert repaired.returncode == 0, repaired.stderr[-2000:]
    assert _check(tmp_path)[0] == []  # up to date now, and recorded
    assert (tmp_path / "build/n51_stale_msgs" / csi.STAMP).read_text() == "msg/Keep.msg\n"
