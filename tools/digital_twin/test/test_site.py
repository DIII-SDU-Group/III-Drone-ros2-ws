from pathlib import Path
import textwrap

import numpy as np
import pytest
import yaml

from iii_twin import collada, site

DAE = textwrap.dedent("""\
    <?xml version="1.0" encoding="utf-8"?>
    <COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1">
      <asset><unit name="meter" meter="1"/><up_axis>Z_UP</up_axis></asset>
      <library_geometries>
        <geometry id="ground-mesh" name="ground"><mesh>
          <source id="ground-pos"><float_array id="ground-pos-array" count="12">-1 -1 0 1 -1 0 1 1 0 -1 1 0</float_array>
            <technique_common><accessor source="#ground-pos-array" count="4" stride="3"/></technique_common></source>
          <vertices id="ground-verts"><input semantic="POSITION" source="#ground-pos"/></vertices>
          <triangles count="2"><input semantic="VERTEX" source="#ground-verts" offset="0"/><input semantic="NORMAL" source="#n" offset="1"/>
            <p>0 0 1 0 2 0 0 0 2 0 3 0</p></triangles>
        </mesh></geometry>
        <geometry id="pylon-mesh" name="pylon"><mesh>
          <source id="pylon-pos"><float_array id="pylon-pos-array" count="9">0 0 0 0.2 0 10 0 0.2 10</float_array>
            <technique_common><accessor source="#pylon-pos-array" count="3" stride="3"/></technique_common></source>
          <vertices id="pylon-verts"><input semantic="POSITION" source="#pylon-pos"/></vertices>
          <triangles count="1"><input semantic="VERTEX" source="#pylon-verts" offset="0"/><p>0 1 2</p></triangles>
        </mesh></geometry>
      </library_geometries>
      <library_visual_scenes><visual_scene id="Scene">
        <node id="EXPORT_GOOGLE_SAT_WM" name="EXPORT_GOOGLE_SAT_WM"><matrix>50 0 0 0 0 50 0 0 0 0 1 0.5 0 0 0 1</matrix>
          <instance_geometry url="#ground-mesh"/></node>
        <node id="PylonAligned" name="PylonAligned"><matrix>1 0 0 3 0 1 0 4 0 0 1 0.5 0 0 0 1</matrix>
          <instance_geometry url="#pylon-mesh"/></node>
      </visual_scene></library_visual_scenes>
    </COLLADA>
    """)


@pytest.fixture
def assets(tmp_path: Path) -> Path:
    root = tmp_path / "assets"
    (root / "worlds").mkdir(parents=True)
    model = root / "world_models" / "test_site"
    (model / "meshes").mkdir(parents=True)
    (model / "meshes" / "visual.dae").write_text(DAE)
    (model / "model.sdf").write_text(
        "<sdf version='1.6'><model name='test_site'><link name='l'><visual name='v'><geometry><mesh>"
        "<uri>model://test_site/meshes/visual.dae</uri></mesh></geometry></visual></link></model></sdf>")
    (model / "conductors.yaml").write_text(yaml.safe_dump({
        "frame_id": "world", "conductor_radius_m": 0.0125,
        "conductors": [{"id": "conductor_1", "samples": [[0, 0, 9], [10, 0, 8.5], [20, 0, 9]]}]}))
    (root / "worlds" / "w.sdf").write_text(
        "<sdf version='1.5'><world name='w'><spherical_coordinates><surface_model>EARTH_WGS84</surface_model>"
        "<latitude_deg>55.47</latitude_deg><longitude_deg>10.33</longitude_deg><elevation>16.0</elevation>"
        "<heading_deg>0</heading_deg></spherical_coordinates>"
        "<include><uri>model://test_site</uri><pose>10 20 -0.5 0 0 0</pose></include></world></sdf>")
    return root


def test_the_site_reads_georeference_conductors_pylons_and_terrain(assets):
    s = site.load(assets, world="w", site_name="test")
    assert s.frame.latitude_deg == 55.47 and s.frame.elevation_m == 16.0
    assert np.allclose(s.model_pose, [10, 20, -0.5, 0, 0, 0])
    assert [c.id for c in s.conductors] == ["conductor_1"] and s.conductor_radius_m == 0.0125
    (pylon,) = s.pylons
    assert np.allclose(pylon.base, [13.0, 24.0, 0.0]) and pylon.top_z == pytest.approx(10.0)
    # The ground plane spans +-50 m about the model at model z 0.5 -> world z 0.0.
    assert np.allclose(s.terrain_height(np.array([[10.0, 20.0], [40.0, 50.0]])), [0.0, 0.0])
    assert np.isnan(s.terrain_height(np.array([[200.0, 0.0]])))[0]


def test_the_shared_site_file_supplies_truth_and_field_alignment(assets, tmp_path, monkeypatch):
    s = site.load(assets, world="w", site_name="test")
    lat, lon, h = s.frame.to_geodetic(s.conductors[0].points)
    shared = {
        "format": "iii_powerline_truth", "format_version": site.shared_truth_module().SITE_FORMAT_VERSION,
        "site": "test", "horizontal_datum": "WGS84",
        "vertical_datum": {"name": "sim_world_elevation_approx_amsl"}, "ground": {"altitude_m": 16.0},
        "source": {"gazebo_origin": {"latitude_deg": 55.47, "longitude_deg": 10.33, "elevation_m": 16.0}},
        "conductors": [{"id": "conductor_1", "radius_m": 0.0125,
                        "points": [[float(a), float(b), float(c)] for a, b, c in zip(lat, lon, h)]}],
        "pylons": [],
        "field_alignment": {"north_m": 9.7, "east_m": -22.9, "applies_to": ["real"], "source": "test"},
    }
    path = tmp_path / "powerline_truth.yaml"
    path.write_text(yaml.safe_dump(shared))
    before = s.conductors[0].points.copy()
    alignment = site.apply_shared_truth(s, path)
    assert np.allclose(s.conductors[0].points, before, atol=1e-3)
    assert np.allclose(site.field_shift_gazebo_xy(alignment, "real"), [22.9, -9.7])
    assert np.allclose(site.field_shift_gazebo_xy(alignment, "sim"), [0.0, 0.0])
    # A stale file (conductors moved) is refused.
    shared["conductors"][0]["points"][0][2] += 0.5
    path.write_text(yaml.safe_dump(shared))
    s2 = site.load(assets, world="w", site_name="test")
    with pytest.raises(ValueError, match="regenerate"):
        site.apply_shared_truth(s2, path)


def test_collada_rejects_non_triangle_polylists(tmp_path):
    bad = DAE.replace('<triangles count="1"><input semantic="VERTEX" source="#pylon-verts" offset="0"/><p>0 1 2</p></triangles>',
                      '<polylist count="1"><input semantic="VERTEX" source="#pylon-verts" offset="0"/><vcount>4</vcount><p>0 1 2 0</p></polylist>')
    path = tmp_path / "bad.dae"
    path.write_text(bad)
    with pytest.raises(ValueError):
        collada.read(path)
