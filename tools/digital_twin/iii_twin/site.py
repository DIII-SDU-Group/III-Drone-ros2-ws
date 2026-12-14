"""The SIM site: the world SDF's georeference, the true conductors, pylons and terrain.

Everything is read from the Simulation assets (never modified):

- ``worlds/<world>.sdf``: ``spherical_coordinates`` (the Gazebo world's WGS84
  origin) and the pose of the included site model;
- ``world_models/<model>/conductors.yaml``: the conductors' centre lines in
  the Gazebo world frame (the same samples the conductor collisions and the
  SIM radar use);
- ``world_models/<model>/meshes/<visual>.dae``: pylons (``Pylon*`` nodes,
  placed at their base), the photogrammetry patch and the satellite ground
  plane (terrain heights).

The conductors and pylons themselves come from the shared site file
``deployment/sites/<site>/powerline_truth.yaml`` (written by
``scripts/workspace/extract_powerline_truth.py``, read with Supervision's
``visualization.site_truth``) once ``apply_shared_truth`` runs, together with
its field alignment (where the real site lies relative to the SIM world).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET

import numpy as np
import yaml

from . import collada
from .geo import GazeboFrame

DEFAULT_WORLD = "hca_full_pylon_setup"
DEFAULT_SITE = "hca"
CALIBRATION_SCHEMA = "iii.site-calibration/v1"
# Terrain: the photogrammetry patch first, the satellite plane outside it.
TERRAIN_NODES = ("mesh1", "EXPORT_GOOGLE_SAT_WM")


def workspace_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "deps/submodule-lock.txt").is_file():
            return parent
    raise RuntimeError("not inside the III-Drone workspace")


def default_assets() -> Path:
    """The Gazebo-simulation-assets checkout: $III_TWIN_ASSETS, this tree's, or the main checkout's."""
    configured = os.environ.get("III_TWIN_ASSETS")
    candidates = [Path(configured)] if configured else []
    root = workspace_root()
    candidates.append(root / "src/III-Drone-Simulation/Gazebo-simulation-assets")
    try:  # a git worktree of the workspace has empty submodule folders
        common = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-common-dir"], capture_output=True,
                                text=True, check=True).stdout.strip()
        candidates.append((root / common).resolve().parent / "src/III-Drone-Simulation/Gazebo-simulation-assets")
    except (OSError, subprocess.CalledProcessError):
        pass
    for candidate in candidates:
        if (candidate / "worlds").is_dir():
            return candidate
    raise FileNotFoundError("Gazebo-simulation-assets not found; set III_TWIN_ASSETS")


def _pose(text: str | None) -> np.ndarray:
    values = [float(v) for v in (text or "").split()] + [0.0] * 6
    return np.array(values[:6])


def _rotation_rpy(roll: float, pitch: float, yaw: float) -> np.ndarray:
    cr, sr, cp, sp, cy, sy = np.cos(roll), np.sin(roll), np.cos(pitch), np.sin(pitch), np.cos(yaw), np.sin(yaw)
    return np.array([
        [cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr],
        [sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr],
        [-sp, cp * sr, cp * cr],
    ])


@dataclass
class Conductor:
    id: str
    points: np.ndarray  # (n, 3) Gazebo world


@dataclass
class Pylon:
    id: str
    base: np.ndarray  # Gazebo world xyz of the placement point
    top_z: float


@dataclass
class Site:
    name: str
    world: str
    assets: Path
    frame: GazeboFrame
    model: str
    model_pose: np.ndarray  # x y z roll pitch yaw of the site model in the world
    conductor_radius_m: float
    conductors: list[Conductor]
    pylons: list[Pylon]
    visual_mesh: Path
    assets_revision: str = ""
    _terrain: np.ndarray | None = field(default=None, repr=False)

    # -- frames ---------------------------------------------------------------------

    def model_to_world(self, xyz: np.ndarray) -> np.ndarray:
        r = _rotation_rpy(*self.model_pose[3:])
        return np.asarray(xyz, dtype=float) @ r.T + self.model_pose[:3]

    # -- terrain --------------------------------------------------------------------

    def terrain(self) -> np.ndarray:
        if self._terrain is None:
            nodes = collada.read(self.visual_mesh)
            tris = []
            for prefix in TERRAIN_NODES:
                for node in nodes:
                    if node.name.startswith(prefix):
                        tris.append(self.model_to_world(node.triangles.reshape(-1, 3)).reshape(-1, 3, 3))
            self._terrain = np.concatenate(tris)
        return self._terrain

    def terrain_height(self, xy) -> np.ndarray:
        """The highest terrain surface (photogrammetry, else the ground plane) under each xy."""
        return collada.heights_at(self.terrain(), xy)

    # -- geometry queries -----------------------------------------------------------

    def conductor_segments(self) -> tuple[np.ndarray, np.ndarray, list[str]]:
        starts, ends, ids = [], [], []
        for conductor in self.conductors:
            starts.append(conductor.points[:-1])
            ends.append(conductor.points[1:])
            ids += [conductor.id] * (len(conductor.points) - 1)
        return np.concatenate(starts), np.concatenate(ends), ids


def _git_revision(path: Path) -> str:
    try:
        return subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def load(assets: Path | None = None, world: str = DEFAULT_WORLD, site_name: str = DEFAULT_SITE) -> Site:
    assets = Path(assets) if assets else default_assets()
    sdf = ET.parse(assets / "worlds" / f"{world}.sdf").getroot().find("world")
    sc = sdf.find("spherical_coordinates")
    surface = (sc.findtext("surface_model") or "EARTH_WGS84").strip()
    if surface != "EARTH_WGS84":
        raise ValueError(f"{world}: surface model {surface} is not EARTH_WGS84")
    frame = GazeboFrame(float(sc.findtext("latitude_deg")), float(sc.findtext("longitude_deg")),
                        float(sc.findtext("elevation") or 0.0), float(sc.findtext("heading_deg") or 0.0))
    include = next(inc for inc in sdf.findall("include")
                   if (assets / "world_models" / re.sub(r"^model://", "", inc.findtext("uri"))).is_dir())
    model = re.sub(r"^model://", "", include.findtext("uri"))
    model_pose = _pose(include.findtext("pose"))
    model_dir = assets / "world_models" / model
    data = yaml.safe_load((model_dir / "conductors.yaml").read_text())
    if data.get("frame_id") != "world":
        raise ValueError(f"{model}/conductors.yaml is in frame {data.get('frame_id')}, not the world")
    conductors = [Conductor(str(c["id"]), np.array(c["samples"], dtype=float)) for c in data["conductors"]]
    visual = ET.parse(model_dir / "model.sdf").getroot().find(".//visual/geometry/mesh/uri").text
    visual_mesh = model_dir / "meshes" / Path(visual).name
    site = Site(site_name, world, assets, frame, model, model_pose, float(data.get("conductor_radius_m", 0.0)),
                conductors, [], visual_mesh, _git_revision(assets))
    for index, node in enumerate(n for n in collada.read(visual_mesh) if n.name.startswith("Pylon")):
        pts = site.model_to_world(node.triangles.reshape(-1, 3))
        # The pylon's foot: the centre of its lowest metre, on its lowest point.
        low = pts[pts[:, 2] < pts[:, 2].min() + 1.0]
        base = np.array([low[:, 0].mean(), low[:, 1].mean(), pts[:, 2].min()])
        site.pylons.append(Pylon(f"pylon_{index + 1}", base, float(pts[:, 2].max())))
    site.pylons.sort(key=lambda p: p.base[0])
    for index, pylon in enumerate(site.pylons):
        pylon.id = f"pylon_{index + 1}"
    return site


# ------------------------------------------------------------ site files


def site_dir(site_name: str = DEFAULT_SITE) -> Path:
    return workspace_root() / "deployment" / "sites" / site_name


def shared_truth_module():
    """The shared site module (Supervision's visualization.site_truth), from the
    installed package or the workspace sources."""
    try:
        from iii_drone_supervision.visualization import site_truth
        return site_truth
    except ImportError:
        pass
    root = workspace_root()
    candidates = [root / "src/III-Drone-Supervision"]
    try:
        common = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-common-dir"], capture_output=True,
                                text=True, check=True).stdout.strip()
        candidates.append((root / common).resolve().parent / "src/III-Drone-Supervision")
    except (OSError, subprocess.CalledProcessError):
        pass
    import importlib.util
    import sys
    for candidate in candidates:
        path = candidate / "iii_drone_supervision/visualization/site_truth.py"
        if path.is_file():
            spec = importlib.util.spec_from_file_location("iii_site_truth", path)
            module = importlib.util.module_from_spec(spec)
            sys.modules["iii_site_truth"] = module
            spec.loader.exec_module(module)
            return module
    raise ImportError("iii_drone_supervision.visualization.site_truth not found")


def truth_path(site_name: str = DEFAULT_SITE) -> Path:
    for root in _workspace_roots():
        path = root / "deployment" / "sites" / site_name / "powerline_truth.yaml"
        if path.is_file():
            return path
    raise FileNotFoundError(f"deployment/sites/{site_name}/powerline_truth.yaml not found "
                            "(scripts/workspace/extract_powerline_truth.py writes it)")


def _workspace_roots() -> list[Path]:
    root = workspace_root()
    roots = [root]
    try:
        common = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-common-dir"], capture_output=True,
                                text=True, check=True).stdout.strip()
        roots.append((root / common).resolve().parent)
    except (OSError, subprocess.CalledProcessError):
        pass
    return roots


def apply_shared_truth(site: Site, path: Path | None = None) -> dict:
    """Replace the conductors and pylons with the shared site file's (the one
    truth ``iii viz play`` uses too) and return its field alignment.

    The file is extracted from the same assets; the conductors must agree
    with ``conductors.yaml`` within a centimetre, else the file is stale.
    """
    module = shared_truth_module()
    shared = module.load_site(path or truth_path(site.name))
    origin = shared.source.get("gazebo_origin", {})
    frame = GazeboFrame(float(origin.get("latitude_deg", site.frame.latitude_deg)),
                        float(origin.get("longitude_deg", site.frame.longitude_deg)),
                        float(origin.get("elevation_m", site.frame.elevation_m)))
    if frame != site.frame:
        raise ValueError(f"the site file's Gazebo origin {frame} differs from the world's {site.frame}: regenerate it")
    by_id = {c.id: c for c in site.conductors}
    conductors = []
    for c in shared.conductors:
        pts = np.array([[p.lat, p.lon, p.alt] for p in c.points])
        xyz = frame.from_geodetic(pts[:, 0], pts[:, 1], pts[:, 2])
        if c.id in by_id and len(by_id[c.id].points) == len(xyz):
            worst = float(np.max(np.linalg.norm(by_id[c.id].points - xyz, axis=1)))
            if worst > 0.01:
                raise ValueError(f"{c.id}: the site file is {worst:.3f} m from the world's conductors.yaml: regenerate it")
        conductors.append(Conductor(c.id, xyz))
    site.conductors = conductors
    pylons = []
    for p in shared.pylons:
        foot = np.array([[q.lat, q.lon, q.alt] for q in p.footprint])
        xyz = frame.from_geodetic(foot[:, 0], foot[:, 1], foot[:, 2])
        pylons.append(Pylon(p.id, np.array([xyz[:, 0].mean(), xyz[:, 1].mean(), xyz[:, 2].min()]),
                            float(p.top_alt - frame.elevation_m)))
    if pylons:
        site.pylons = pylons
    a = shared.field_alignment
    return {"north_m": a.north_m, "east_m": a.east_m, "applies_to": list(a.applies_to), "source": a.source} if a else {}


def field_shift_gazebo_xy(alignment: dict, profile: str) -> np.ndarray:
    """The Gazebo xy shift that places a real flight on the SIM site (minus the field alignment)."""
    if not alignment or profile not in alignment.get("applies_to", []):
        return np.zeros(2)
    return np.array([-alignment["east_m"], -alignment["north_m"]])


def calibration_path(site_name: str = DEFAULT_SITE) -> Path:
    """The twin's calibration file, beside the shared site file."""
    return site_dir(site_name) / "calibration.yaml"


def read_calibration(site_name: str = DEFAULT_SITE) -> dict:
    path = calibration_path(site_name)
    if not path.is_file():
        return {"schema": CALIBRATION_SCHEMA, "site": site_name}
    return yaml.safe_load(path.read_text()) or {}
