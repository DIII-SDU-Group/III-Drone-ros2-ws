"""A minimal COLLADA reader: world-space triangles per node (no third-party deps).

Enough for the SIM world meshes (Blender exports): node <matrix> transforms
(nested), <instance_geometry>, <triangles>/<polylist> of triangles with a
POSITION input. Used for terrain heights, not for rendering.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np


@dataclass
class MeshNode:
    name: str
    geometry: str
    triangles: np.ndarray  # (n, 3, 3) in the file's root frame


def _ns(root) -> str:
    return root.tag.split("}")[0] + "}" if root.tag.startswith("{") else ""


def _geometries(root, ns: str) -> dict[str, np.ndarray]:
    found = {}
    for geometry in root.iter(ns + "geometry"):
        mesh = geometry.find(ns + "mesh")
        if mesh is None:
            continue
        sources = {}
        for source in mesh.findall(ns + "source"):
            array = source.find(ns + "float_array")
            accessor = source.find(f"{ns}technique_common/{ns}accessor")
            if array is None or accessor is None:
                continue
            stride = int(accessor.attrib.get("stride", "3"))
            values = np.array(array.text.split(), dtype=float)
            sources["#" + source.attrib["id"]] = values.reshape(-1, stride)
        vertices = {}
        for vertex in mesh.findall(ns + "vertices"):
            for inp in vertex.findall(ns + "input"):
                if inp.attrib.get("semantic") == "POSITION":
                    vertices["#" + vertex.attrib["id"]] = sources[inp.attrib["source"]]
        triangles = []
        for prim in list(mesh.findall(ns + "triangles")) + list(mesh.findall(ns + "polylist")):
            inputs = prim.findall(ns + "input")
            stride = max(int(i.attrib.get("offset", "0")) for i in inputs) + 1
            position = None
            for inp in inputs:
                if inp.attrib.get("semantic") == "VERTEX":
                    position = (vertices[inp.attrib["source"]], int(inp.attrib.get("offset", "0")))
                elif inp.attrib.get("semantic") == "POSITION":
                    position = (sources[inp.attrib["source"]], int(inp.attrib.get("offset", "0")))
            p = prim.find(ns + "p")
            if position is None or p is None or p.text is None:
                continue
            indices = np.array(p.text.split(), dtype=np.int64).reshape(-1, stride)[:, position[1]]
            if prim.tag.endswith("polylist"):
                vcount = np.array(prim.find(ns + "vcount").text.split(), dtype=np.int64)
                if not np.all(vcount == 3):
                    raise ValueError(f"{geometry.attrib.get('id')}: only triangle polylists are supported")
            triangles.append(position[0][indices].reshape(-1, 3, 3))
        if triangles:
            found["#" + geometry.attrib["id"]] = np.concatenate(triangles)
    return found


def read(path: Path) -> list[MeshNode]:
    root = ET.parse(path).getroot()
    ns = _ns(root)
    geometries = _geometries(root, ns)
    unit = root.find(f"{ns}asset/{ns}unit")
    scale = float(unit.attrib.get("meter", "1")) if unit is not None else 1.0
    up = root.find(f"{ns}asset/{ns}up_axis")
    if up is not None and up.text.strip() != "Z_UP":
        raise ValueError(f"{path}: only Z_UP files are supported, not {up.text}")
    nodes: list[MeshNode] = []

    def walk(node, parent: np.ndarray) -> None:
        matrix = node.find(ns + "matrix")
        local = np.array(matrix.text.split(), dtype=float).reshape(4, 4) if matrix is not None else np.eye(4)
        transform = parent @ local
        for instance in node.findall(ns + "instance_geometry"):
            tris = geometries.get(instance.attrib["url"])
            if tris is None:
                continue
            flat = tris.reshape(-1, 3)
            moved = flat @ transform[:3, :3].T + transform[:3, 3]
            nodes.append(MeshNode(node.attrib.get("name", ""), instance.attrib["url"][1:],
                                  (moved * scale).reshape(-1, 3, 3)))
        for child in node.findall(ns + "node"):
            walk(child, transform)

    for scene in root.iter(ns + "visual_scene"):
        for node in scene.findall(ns + "node"):
            walk(node, np.eye(4))
    return nodes


def heights_at(triangles: np.ndarray, xy: np.ndarray) -> np.ndarray:
    """The highest surface z under each (x, y), NaN where no triangle covers it."""
    xy = np.atleast_2d(np.asarray(xy, dtype=float))
    a, b, c = triangles[:, 0], triangles[:, 1], triangles[:, 2]
    lo = np.minimum(np.minimum(a[:, :2], b[:, :2]), c[:, :2])
    hi = np.maximum(np.maximum(a[:, :2], b[:, :2]), c[:, :2])
    out = np.full(len(xy), np.nan)
    v0 = b[:, :2] - a[:, :2]
    v1 = c[:, :2] - a[:, :2]
    den = v0[:, 0] * v1[:, 1] - v1[:, 0] * v0[:, 1]
    for i, point in enumerate(xy):
        cand = np.nonzero(np.all(lo <= point, axis=1) & np.all(hi >= point, axis=1) & (np.abs(den) > 1e-12))[0]
        if len(cand) == 0:
            continue
        v2 = point - a[cand, :2]
        d = den[cand]
        u = (v2[:, 0] * v1[cand, 1] - v1[cand, 0] * v2[:, 1]) / d
        v = (v0[cand, 0] * v2[:, 1] - v2[:, 0] * v0[cand, 1]) / d
        inside = (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9)
        if not np.any(inside):
            continue
        cc = cand[inside]
        z = a[cc, 2] + u[inside] * (b[cc, 2] - a[cc, 2]) + v[inside] * (c[cc, 2] - a[cc, 2])
        out[i] = z.max()
    return out
