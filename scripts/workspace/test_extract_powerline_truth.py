"""extract_powerline_truth.py: the site file is a faithful, up-to-date extraction of the SIM world."""

from importlib.util import module_from_spec, spec_from_file_location
import math
from pathlib import Path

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
    data = extract.extract(ASSETS)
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
