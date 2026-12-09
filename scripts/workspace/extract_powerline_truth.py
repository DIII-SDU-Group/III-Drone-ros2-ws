#!/usr/bin/env python3
"""Extract the true power-line structure of the SIM field site into a georeferenced site file.

One-time (rerun when the SIM world's conductors, pylons or origin change):

    python3 scripts/workspace/extract_powerline_truth.py            # writes deployment/sites/hca/powerline_truth.yaml
    python3 scripts/workspace/extract_powerline_truth.py --check    # exit 1 if the file is out of date

Reads only (never modifies) the Gazebo assets of III-Drone-Simulation
(the nested Gazebo-simulation-assets submodule):

- ``worlds/hca_full_pylon_setup.sdf``: ``<spherical_coordinates>`` (the WGS84
  origin of the Gazebo frame, x east / y north / z up, heading 0) and the pose at
  which the world includes the ``hcaa_pylon_setup`` model;
- ``world_models/hcaa_pylon_setup/conductors.yaml``: the conductor centrelines in
  the Gazebo world frame (the same samples the SIM radar and gripper use);
- ``world_models/hcaa_pylon_setup/meshes/V1_world_slimmer.dae``: the pylon meshes
  (``PylonAligned*``), whose bounding boxes give each pylon's footprint, base and
  top in the model frame.

Gazebo local -> WGS84 is gz-math's conversion (ENU about the origin on the WGS84
ellipsoid; iii_drone_supervision.visualization.site_truth.enu_to_geodetic).
The altitude is the SDF ``<elevation>`` plus the Gazebo z, so it is in whatever
datum that elevation is; the file says so (vertical_datum).

``field_alignment``: the SIM world's georeference is not exactly the real
site's. ``--align-pylon-overview <pylon_overview.yaml>`` (a stored pylon overview
captured in the field with RTK) measures the horizontal shift from the SIM
pylons to the captured ones and writes it; without the option, the shift
already in the output file is kept.
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

import yaml

CHECKOUT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(CHECKOUT / "src" / "III-Drone-Supervision"))
from iii_drone_supervision.visualization import site_truth  # noqa: E402

ASSETS_RELATIVE = Path("src/III-Drone-Simulation/Gazebo-simulation-assets")
WORLD = Path("worlds/hca_full_pylon_setup.sdf")
MODEL = "hcaa_pylon_setup"
CONDUCTORS = Path("world_models/hcaa_pylon_setup/conductors.yaml")
MESH = Path("world_models/hcaa_pylon_setup/meshes/V1_world_slimmer.dae")
PYLON_NODE = re.compile(r"^PylonAligned(\.\d+)?$")
COLLADA = "{http://www.collada.org/2005/11/COLLADASchema}"
DEFAULT_OUTPUT = Path("deployment/sites/hca/powerline_truth.yaml")

VERTICAL_DATUM_NOTE = (
    "altitude_m = the world's <elevation> + the Gazebo z. Gazebo treats <elevation> as "
    "height above the WGS84 ellipsoid when it converts, but the photogrammetry's 16.0 m is "
    "close to the airfield's height above mean sea level (HCA airport, about 17 m AMSL; the "
    "ellipsoidal height there is about 40 m more). In the 2026-12-08 field flights PX4 "
    "(AMSL, RTK) put the aircraft standing on the ground at 16.06 m. Treat it as "
    "approximately AMSL and correct the rest with the datum offset "
    "(ground_layers_node: datum_offset_m, or datum_offset_m: auto before takeoff)."
)


def default_assets() -> Path:
    for root in (CHECKOUT, _main_checkout()):
        if root is not None and (root / ASSETS_RELATIVE / WORLD).is_file():
            return root / ASSETS_RELATIVE
    return CHECKOUT / ASSETS_RELATIVE


def _main_checkout() -> Path | None:
    """The main checkout when this one is a git worktree (submodules live there)."""
    try:
        common = subprocess.run(["git", "-C", str(CHECKOUT), "rev-parse", "--path-format=absolute",
                                 "--git-common-dir"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    return Path(common).parent


def read_world(world: Path) -> dict:
    text = world.read_text(encoding="utf-8")
    root = ET.fromstring(text)
    spherical = root.find(".//spherical_coordinates")
    if spherical is None:
        raise SystemExit(f"{world}: no <spherical_coordinates>")
    values = {tag: spherical.findtext(tag) for tag in
              ("surface_model", "latitude_deg", "longitude_deg", "elevation", "heading_deg")}
    if values["surface_model"] != "EARTH_WGS84":
        raise SystemExit(f"{world}: surface_model {values['surface_model']}, expected EARTH_WGS84")
    heading = float(values["heading_deg"] or 0.0)
    if abs(heading) > 1e-9:
        raise SystemExit(f"{world}: heading_deg {heading}; only heading 0 (ENU) is supported")
    frame = spherical.findtext("world_frame_orientation") or "ENU"
    if frame != "ENU":
        raise SystemExit(f"{world}: world_frame_orientation {frame}; only ENU is supported")
    match = re.search(rf"<uri>model://{MODEL}</uri>\s*<pose[^>]*>([^<]+)</pose>", text)
    if match is None:
        raise SystemExit(f"{world}: no pose for the {MODEL} include")
    x, y, z, roll, pitch, yaw = (float(v) for v in match.group(1).split())
    if abs(roll) + abs(pitch) + abs(yaw) > 1e-12:
        raise SystemExit(f"{world}: the {MODEL} include is rotated; only translation is supported")
    return {"lat": float(values["latitude_deg"]), "lon": float(values["longitude_deg"]),
            "elevation": float(values["elevation"]), "model_offset": (x, y, z)}


def read_pylons(mesh: Path) -> list[dict]:
    """Bounding box of each PylonAligned* mesh node, in the model frame."""
    root = ET.parse(mesh).getroot()
    if (root.findtext(f".//{COLLADA}up_axis") or "Y_UP") != "Z_UP":
        raise SystemExit(f"{mesh}: expected Z_UP")
    unit = root.find(f".//{COLLADA}unit")
    if unit is not None and abs(float(unit.get("meter", "1")) - 1.0) > 1e-12:
        raise SystemExit(f"{mesh}: expected metre units")
    positions = {}
    for geometry in root.iter(f"{COLLADA}geometry"):
        sources = {s.get("id"): s for s in geometry.iter(f"{COLLADA}source")}
        for vertices in geometry.iter(f"{COLLADA}vertices"):
            for item in vertices.findall(f"{COLLADA}input"):
                if item.get("semantic") == "POSITION":
                    values = sources[item.get("source")[1:]].find(f"{COLLADA}float_array").text.split()
                    positions[geometry.get("id")] = [
                        tuple(float(v) for v in values[i:i + 3]) for i in range(0, len(values), 3)]
    pylons = []
    for node in root.iter(f"{COLLADA}node"):
        if not PYLON_NODE.match(node.get("name") or ""):
            continue
        matrix_text = node.findtext(f"{COLLADA}matrix")
        m = [float(v) for v in matrix_text.split()] if matrix_text else [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
        instance = node.find(f"{COLLADA}instance_geometry")
        points = [(m[0] * x + m[1] * y + m[2] * z + m[3], m[4] * x + m[5] * y + m[6] * z + m[7],
                   m[8] * x + m[9] * y + m[10] * z + m[11]) for x, y, z in positions[instance.get("url")[1:]]]
        lows = [min(p[i] for p in points) for i in range(3)]
        highs = [max(p[i] for p in points) for i in range(3)]
        pylons.append({"name": node.get("name"), "min": lows, "max": highs})
    if not pylons:
        raise SystemExit(f"{mesh}: no PylonAligned* nodes")
    return sorted(pylons, key=lambda p: -(p["min"][0] + p["max"][0]))  # east first, like the conductor samples


def extract(assets: Path) -> dict:
    world = read_world(assets / WORLD)
    lat0, lon0, h0 = world["lat"], world["lon"], world["elevation"]
    ox, oy, oz = world["model_offset"]
    conductors_raw = yaml.safe_load((assets / CONDUCTORS).read_text(encoding="utf-8"))
    if conductors_raw.get("frame_id") != "world":
        raise SystemExit(f"{CONDUCTORS}: expected frame_id world")
    radius = float(conductors_raw.get("conductor_radius_m", 0.0))

    def geo(east: float, north: float, up: float) -> list[float]:
        lat, lon, alt = site_truth.enu_to_geodetic(east, north, up, lat0, lon0, h0)
        return [round(lat, 10), round(lon, 10), round(alt, 4)]

    conductors = [
        {"id": c["id"], "radius_m": radius, "points": [geo(*sample) for sample in c["samples"]]}
        for c in conductors_raw["conductors"]
    ]
    pylons = []
    for index, pylon in enumerate(read_pylons(assets / MESH), start=1):
        (x0, y0, z0), (x1, y1, z1) = pylon["min"], pylon["max"]
        corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        base, top = z0 + oz, z1 + oz
        pylons.append({
            "id": f"pylon_{index}",
            "mesh_node": pylon["name"],
            "base_altitude_m": round(h0 + base, 4),
            "top_altitude_m": round(h0 + top, 4),
            "footprint": [geo(x + ox, y + oy, base) for x, y in corners],
        })
    commit = subprocess.run(["git", "-C", str(assets), "rev-parse", "HEAD"], capture_output=True, text=True)
    return {
        "format": site_truth.SITE_FORMAT,
        "format_version": site_truth.SITE_FORMAT_VERSION,
        "site": "hca",
        "description": "HCA airport power-line test site (2 pylons, 4 conductors), from the SIM world's photogrammetry",
        "source": {
            "assets": "src/III-Drone-Simulation/Gazebo-simulation-assets",
            "assets_commit": commit.stdout.strip() if commit.returncode == 0 else "unknown",
            "world": str(WORLD), "conductors": str(CONDUCTORS), "pylons": f"{MESH} (PylonAligned* bounding boxes)",
            "extracted_by": "scripts/workspace/extract_powerline_truth.py",
            "gazebo_origin": {"latitude_deg": lat0, "longitude_deg": lon0, "elevation_m": h0,
                              "frame": "ENU, heading 0", "model_offset_m": [ox, oy, oz]},
        },
        "horizontal_datum": "WGS84",
        "vertical_datum": {"name": "sim_world_elevation_approx_amsl", "note": VERTICAL_DATUM_NOTE},
        "ground": {"altitude_m": round(h0, 4),
                   "note": "the SIM world's flat ground plane, Gazebo z = 0 (pylon bases at -0.04 and -0.18 m)"},
        "conductors": conductors,
        "pylons": pylons,
    }


def alignment_block(output: Path, pylon_overview: Path | None, data: dict) -> dict | None:
    if pylon_overview is None:
        if not output.is_file():
            return None
        current = yaml.safe_load(output.read_text(encoding="utf-8")) or {}
        return current.get("field_alignment")
    site = site_truth.parse_site(data)
    overview = site_truth.load_pylon_overview(pylon_overview)
    north, east, spread = site_truth.pylon_alignment(site, [p.position for p in overview.pylons])
    raw = yaml.safe_load(pylon_overview.read_text(encoding="utf-8"))
    captures = ", ".join(f"pylon {p['id']} {p.get('captured_at_utc', '?')} ({p.get('gnss', {}).get('fix', '?')})"
                         for p in raw.get("pylons") or ())
    return {
        "north_m": round(north, 3),
        "east_m": round(east, 3),
        "applies_to": ["real"],
        "spread_m": round(spread, 3),
        "source": f"stored pylon overview {pylon_overview.name}: {captures}; the captured aircraft positions "
                  "over the pylons minus the SIM pylon centres",
        "note": "the real site lies this far from the SIM world's georeference; the SIM itself needs no shift",
    }


def render(data: dict) -> str:
    header = ("# GENERATED by scripts/workspace/extract_powerline_truth.py from the SIM world; do not edit.\n"
              "# Regenerate: python3 scripts/workspace/extract_powerline_truth.py (docs/live-visualization.md).\n"
              "# Points are [latitude_deg, longitude_deg, altitude_m]; see vertical_datum for the altitude.\n")
    return header + yaml.safe_dump(data, sort_keys=False, default_flow_style=None, width=120)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--assets", type=Path, default=None, help="Gazebo-simulation-assets checkout")
    parser.add_argument("--output", type=Path, default=CHECKOUT / DEFAULT_OUTPUT)
    parser.add_argument("--check", action="store_true", help="exit 1 if the output differs from a fresh extraction")
    parser.add_argument("--align-pylon-overview", type=Path, default=None,
                        help="a stored pylon_overview.yaml from the field: measure field_alignment from it")
    args = parser.parse_args(argv)
    assets = args.assets or default_assets()
    data = extract(assets)
    alignment = alignment_block(args.output, args.align_pylon_overview, data)
    if alignment:
        data["field_alignment"] = alignment
    text = render(data)
    if args.check:
        current = args.output.read_text(encoding="utf-8") if args.output.is_file() else ""
        if current != text:
            print(f"{args.output} is out of date; rerun {Path(__file__).name}", file=sys.stderr)
            return 1
        print(f"{args.output} is up to date")
        return 0
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text, encoding="utf-8")
    site = site_truth.load_site(args.output)  # validates
    print(f"Wrote {args.output}: {len(site.conductors)} conductors, {len(site.pylons)} pylons (assets {assets})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
