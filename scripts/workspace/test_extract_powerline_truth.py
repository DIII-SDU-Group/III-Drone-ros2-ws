"""extract_powerline_truth.py: the site file and its meshes are a faithful, up-to-date extraction of the SIM world."""

from importlib.util import module_from_spec, spec_from_file_location
import math
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import pytest
import yaml

SCRIPT = Path(__file__).with_name("extract_powerline_truth.py")
SPEC = spec_from_file_location("extract_powerline_truth", SCRIPT)
assert SPEC and SPEC.loader
extract = module_from_spec(SPEC)
SPEC.loader.exec_module(extract)
site_truth = extract.site_truth

ASSETS = extract.default_assets()
needs_assets = pytest.mark.skipif(not (ASSETS / extract.WORLD).is_file(),
                                  reason="Gazebo-simulation-assets is not checked out")


@needs_assets
def test_the_committed_site_file_is_up_to_date():
    assert extract.main(["--check"]) == 0


@needs_assets
def test_a_known_conductor_sample_and_pylon_round_trip_through_wgs84():
    world = extract.read_world(ASSETS / extract.WORLD)
    lat0, lon0, h0 = world["lat"], world["lon"], world["elevation"]
    assert (lat0, lon0, h0) == (55.47009678, 10.32940528, 16.0)
    data, _ = extract.extract(ASSETS)
    sample = yaml.safe_load((ASSETS / extract.CONDUCTORS).read_text())["conductors"][0]["samples"][0]
    assert sample == [11.444951, -2.396326, 9.773718]  # conductor_1's east end in the Gazebo world
    lat, lon, alt = data["conductors"][0]["points"][0]
    back = site_truth.geodetic_to_enu(lat, lon, alt, lat0, lon0, h0)
    assert math.dist(back, sample) < 2e-3
    # 11.4 m east, 2.4 m south of the origin, 9.77 m up (plus the elevation).
    assert lat < lat0 and lon > lon0 and alt == pytest.approx(h0 + 9.7737, abs=1e-3)
    # pylon_1 is the PylonAligned mesh: model bounding box x 0.08..3.13, y -23.48..-19.88, z 0.51..10.22,
    # placed at the include pose (10, 19, -0.55).
    pylon = data["pylons"][0]
    assert pylon["mesh_node"] == "PylonAligned"
    corners = [site_truth.geodetic_to_enu(*q, lat0, lon0, h0) for q in pylon["footprint"]]
    assert min(c[0] for c in corners) == pytest.approx(10.08, abs=0.01)
    assert max(c[1] for c in corners) == pytest.approx(-0.88, abs=0.01)
    assert pylon["base_altitude_m"] == pytest.approx(h0 - 0.04, abs=0.01)
    assert pylon["top_altitude_m"] == pytest.approx(h0 + 9.67, abs=0.01)


@needs_assets
def test_regeneration_keeps_the_field_alignment(tmp_path):
    committed = extract.CHECKOUT / extract.DEFAULT_OUTPUT
    target = tmp_path / "powerline_truth.yaml"
    target.write_text(committed.read_text())
    assert extract.main(["--output", str(target)]) == 0
    assert yaml.safe_load(target.read_text())["field_alignment"] == yaml.safe_load(committed.read_text())["field_alignment"]
    site = site_truth.load_site(target)
    assert site.field_alignment is not None and site.field_alignment.applies_to == ("real",)


def _world_nodes(path: Path) -> dict[str, list[float]]:
    """name -> 4x4 row-major matrix of every node of a COLLADA file, read independently of the extractor."""
    ns = "{http://www.collada.org/2005/11/COLLADASchema}"
    return {node.get("name"): [float(v) for v in (node.findtext(f"{ns}matrix") or "").split()]
            for node in ET.parse(path).getroot().iter(f"{ns}node")}


@needs_assets
def test_every_pylon_of_the_world_is_placed_as_the_world_places_it():
    world = extract.read_world(ASSETS / extract.WORLD)
    lat0, lon0, h0 = world["lat"], world["lon"], world["elevation"]
    include = world["model_offset"]
    assert include == (10.0, 19.0, -0.55)
    nodes = _world_nodes(ASSETS / extract.MESH)
    world_pylons = sorted(name for name in nodes if re.fullmatch(r"PylonAligned(\.\d+)?", name))
    assert world_pylons == ["PylonAligned", "PylonAligned.001"]
    site = yaml.safe_load((extract.CHECKOUT / extract.DEFAULT_OUTPUT).read_text())
    assert sorted(p["mesh_node"] for p in site["pylons"]) == world_pylons  # every pylon, once
    for pylon in site["pylons"]:
        m = nodes[pylon["mesh_node"]]
        mesh = pylon["mesh"]
        # Position: the include pose plus the node's translation, back from WGS84 to the 0.1 mm the file keeps.
        east, north, up = site_truth.geodetic_to_enu(*mesh["position"], lat0, lon0, h0)
        assert math.dist((east, north, up), (include[0] + m[3], include[1] + m[7], include[2] + m[11])) < 2e-3
        # Turn about z and scale from the node matrix (no roll or pitch in the world).
        assert m[2] == m[6] == m[8] == m[9] == 0.0
        assert mesh["yaw_deg"] == pytest.approx(math.degrees(math.atan2(m[4], m[0])), abs=1e-6)
        assert mesh["scale"] == pytest.approx(math.hypot(m[0], m[4]), abs=1e-6) == pytest.approx(1.0, abs=1e-6)
        assert mesh["file"] == extract.PYLON_MESH and mesh["rgba"] == [0.45, 0.48, 0.5, 1.0]
    # pylon_1 (east) at the include pose (10, 19, -0.55) plus (1.58, -21.76, 0.51), turned 75.39 deg.
    first = site["pylons"][0]["mesh"]
    assert site_truth.geodetic_to_enu(*first["position"], lat0, lon0, h0) == pytest.approx(
        (11.57975, -2.7572, -0.041512), abs=2e-3)
    assert first["yaw_deg"] == pytest.approx(75.3927, abs=1e-3)


@needs_assets
def test_the_pylon_mesh_is_the_worlds_geometry_decimated():
    _, files = extract.extract(ASSETS)
    corners, count = extract.read_stl(files[extract.PYLON_MESH])
    root = extract._collada(ASSETS / extract.MESH)
    source = [p for p in extract.read_pylons(ASSETS / extract.MESH, root) if p["name"] == "PylonAligned"][0]
    assert len(source["faces"]) == 147752 and 30000 < count < 60000
    # The same shape: the bounding box to within one clustering cell, in the node's own frame.
    assert corners.min(axis=0) == pytest.approx(source["positions"].min(axis=0), abs=extract.DECIMATION_CELL_M)
    assert corners.max(axis=0) == pytest.approx(source["positions"].max(axis=0), abs=extract.DECIMATION_CELL_M)
    site = yaml.safe_load((extract.CHECKOUT / extract.DEFAULT_OUTPUT).read_text())
    assert site["meshes"][extract.PYLON_MESH]["triangles"] == count
    assert site["meshes"][extract.PYLON_MESH]["source_triangles"] == 147752


@needs_assets
def test_only_the_pylons_are_meshes_and_the_ground_is_only_an_altitude():
    world = extract.read_world(ASSETS / extract.WORLD)
    h0 = world["elevation"]
    m = _world_nodes(ASSETS / extract.COLLISION_MESH)[extract.GROUND_NODE]
    site = yaml.safe_load((extract.CHECKOUT / extract.DEFAULT_OUTPUT).read_text())
    # The datum estimate's ground: the collision ground quad's height (Gazebo z -0.03 m); it is not drawn.
    assert site["ground"]["altitude_m"] == pytest.approx(h0 + m[11] - 0.55, abs=1e-3) == pytest.approx(15.97)
    assert "mesh" not in site["ground"]
    _, files = extract.extract(ASSETS)
    assert list(files) == [extract.PYLON_MESH]
    mesh_dir = extract.CHECKOUT / extract.DEFAULT_OUTPUT.parent / extract.MESH_DIR
    assert sorted(path.name for path in mesh_dir.iterdir()) == ["pylon.stl"]  # no ground, photo or terrain


@needs_assets
def test_check_flags_a_mesh_that_is_no_longer_extracted(tmp_path):
    committed = extract.CHECKOUT / extract.DEFAULT_OUTPUT
    target = tmp_path / "powerline_truth.yaml"
    target.write_text(committed.read_text())
    assert extract.main(["--output", str(target)]) == 0
    assert extract.main(["--output", str(target), "--check"]) == 0
    stray = tmp_path / extract.MESH_DIR / "ground.jpg"
    stray.write_bytes(b"old")
    assert extract.main(["--output", str(target), "--check"]) == 1
    assert extract.main(["--output", str(target)]) == 0 and not stray.exists()  # regeneration drops it
    assert extract.main(["--output", str(target), "--check"]) == 0


def test_vertex_clustering_merges_within_a_cell_and_keeps_orientation():
    import numpy as np

    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0.001, 0.001, 0], [1.002, 0, 0]], dtype=float)
    faces = np.array([[0, 1, 2], [3, 4, 2], [0, 3, 1]])  # the second repeats the first; the third collapses
    merged, tri = extract.cluster_decimate(positions, faces, 0.01)
    assert len(merged) == 3 and len(tri) == 1
    a, b, c = merged[tri[0]]
    assert np.cross(b - a, c - a)[2] > 0  # still counterclockwise seen from +z
    data = extract.stl_bytes(merged, tri)
    corners, count = extract.read_stl(data)
    assert count == 1 and len(data) == 84 + 50 and corners[1] == pytest.approx([1.001, 0, 0])
