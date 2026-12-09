from pathlib import Path

import yaml
from launch_ros.actions import Node

from conftest import WORKSPACE_ROOT

from iii_drone_configuration._native import NativeConfiguratorCore


CONFIG_PACKAGE_ROOT = WORKSPACE_ROOT / "src/III-Drone-Configuration"
CONFIG_SOURCE_DIR = CONFIG_PACKAGE_ROOT / "config"
PARAMETER_MANIFEST = CONFIG_SOURCE_DIR / "parameters" / "parameter_manifest.yaml"


def _load_runtime_parameters(path: Path) -> dict[str, object]:
    with path.open("r") as file:
        return (yaml.safe_load(file) or {}).get("/**", {}).get("ros__parameters", {})


def _active_parameter_set(profile_name: str) -> Path:
    selector_data = (
        yaml.safe_load(
            (CONFIG_SOURCE_DIR / "profiles" / f"{profile_name}.yaml").read_text()
        )
        or {}
    )
    active_reference = selector_data.get("active_parameter_set", "tracked/default.yaml")
    return CONFIG_SOURCE_DIR / "parameter_sets" / profile_name / active_reference


def _entity_parameter_files(description) -> set[str]:
    """The parameter file of every node the system graph launches."""
    from launch.actions import GroupAction

    files = set()
    for group in description.entities:
        assert isinstance(group, GroupAction)
        for entity in group.get_sub_entities():
            if not isinstance(entity, Node) or not entity._Node__parameters:
                continue
            parameter_file = entity._Node__parameters[0]
            files.add(parameter_file.param_file[0].text)
    return files


def test_production_runtime_parameter_files_cover_managed_schema():
    managed_names = set(
        NativeConfiguratorCore(str(PARAMETER_MANIFEST)).schema_parameter_names()
    )
    real_params = _load_runtime_parameters(_active_parameter_set("real"))
    sim_params = _load_runtime_parameters(_active_parameter_set("sim"))

    missing_real = sorted(managed_names - set(real_params))
    missing_sim = sorted(managed_names - set(sim_params))

    assert (
        not missing_real
    ), f"ros_params_real.yaml is missing managed keys: {missing_real[:10]}"
    assert (
        not missing_sim
    ), f"ros_params_sim.yaml is missing managed keys: {missing_sim[:10]}"


def test_the_system_graph_selects_each_profiles_parameter_set(tmp_path, monkeypatch):
    # The supervised system graph (iii_drone_supervision.system_spec) is the
    # one launch path: every node it launches with a parameter file reads its
    # profile's active set. The configuration server is a boot-level entity
    # (not in the launch graph) and resolves the same set itself.
    from iii_drone_supervision.system_spec import build_system_launch_description

    iii_config_dir = tmp_path / "iii_drone"
    monkeypatch.setenv("CONFIG_BASE_DIR", str(tmp_path))
    monkeypatch.setenv("III_OPERATIONS_ROOT", str(tmp_path / "operations"))
    monkeypatch.setenv("WORKSPACE_DIR", str(WORKSPACE_ROOT))
    monkeypatch.delenv("III_SYSTEM_PARAMETER_FILE", raising=False)

    # Start from an empty writable root: the graph must reconcile each
    # profile's own selector scope from the installed (ament) contract, which
    # also writes the authenticated state binding.
    assert not iii_config_dir.exists()

    for profile_name in ("real", "sim"):
        description = build_system_launch_description(profile_name)
        assert _entity_parameter_files(description) == {
            str(iii_config_dir / "parameter_sets" / profile_name / "tracked" / "default.yaml")
        }
        assert (iii_config_dir / "state" / profile_name / "contract.json").is_file()
