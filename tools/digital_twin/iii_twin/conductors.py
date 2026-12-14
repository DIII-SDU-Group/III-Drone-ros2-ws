"""Distances to the true conductors (polylines in the Gazebo world)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class Nearest:
    distance: np.ndarray    # (n,) 3D distance to the nearest conductor
    conductor: np.ndarray   # (n,) index of that conductor
    closest: np.ndarray     # (n, 3) closest point on it
    direction: np.ndarray   # (n, 3) its unit direction there
    lateral: np.ndarray     # (n,) signed horizontal offset across the conductor
    vertical: np.ndarray    # (n,) signed vertical offset (+ above the conductor)
    along: np.ndarray       # (n,) position along the conductor's polyline (m from its first sample)


class ConductorSet:
    def __init__(self, ids: list[str], polylines: list[np.ndarray], extend_m: float = 0.0):
        """``extend_m``: continue each conductor straight past its ends (its end
        segments' directions), so points beyond the modelled span are measured
        across the line rather than to its end point."""
        self.ids = list(ids)
        self.extend_m = extend_m
        self.spans = []
        starts, ends, owner, offsets = [], [], [], []
        for k, line in enumerate(polylines):
            line = np.asarray(line, dtype=float)
            self.spans.append((0.0, float(np.sum(np.linalg.norm(np.diff(line, axis=0), axis=1)))))
            if extend_m > 0:
                head = (line[0] - line[1]) / np.linalg.norm(line[0] - line[1])
                tail = (line[-1] - line[-2]) / np.linalg.norm(line[-1] - line[-2])
                line = np.vstack([line[0] + head * extend_m, line, line[-1] + tail * extend_m])
            starts.append(line[:-1])
            ends.append(line[1:])
            owner += [k] * (len(line) - 1)
            seg_len = np.linalg.norm(line[1:] - line[:-1], axis=1)
            offsets.append(np.concatenate([[0.0], np.cumsum(seg_len)[:-1]]))
        self.a = np.concatenate(starts)
        self.b = np.concatenate(ends)
        self.owner = np.array(owner)
        self.seg_offset = np.concatenate(offsets)
        self.d = self.b - self.a
        self.len2 = np.einsum("ij,ij->i", self.d, self.d)

    @classmethod
    def from_site(cls, site, extend_m: float = 60.0) -> "ConductorSet":
        return cls([c.id for c in site.conductors], [c.points for c in site.conductors], extend_m)

    def nearest(self, points: np.ndarray, chunk: int = 20000) -> Nearest:
        points = np.atleast_2d(np.asarray(points, dtype=float))
        n = len(points)
        dist = np.empty(n)
        seg = np.empty(n, dtype=int)
        frac = np.empty(n)
        for s in range(0, n, chunk):
            p = points[s:s + chunk]
            ap = p[:, None, :] - self.a[None, :, :]
            t = np.clip(np.einsum("nsk,sk->ns", ap, self.d) / self.len2[None, :], 0.0, 1.0)
            closest = self.a[None] + t[..., None] * self.d[None]
            d2 = np.sum((p[:, None, :] - closest) ** 2, axis=-1)
            j = np.argmin(d2, axis=1)
            dist[s:s + chunk] = np.sqrt(d2[np.arange(len(p)), j])
            seg[s:s + chunk] = j
            frac[s:s + chunk] = t[np.arange(len(p)), j]
        closest = self.a[seg] + frac[:, None] * self.d[seg]
        direction = self.d[seg] / np.sqrt(self.len2[seg])[:, None]
        offset = points - closest
        horizontal = np.stack([-direction[:, 1], direction[:, 0], np.zeros(n)], axis=1)
        horizontal /= np.maximum(np.linalg.norm(horizontal, axis=1, keepdims=True), 1e-12)
        return Nearest(dist, self.owner[seg], closest, direction,
                       np.einsum("ij,ij->i", offset, horizontal), offset[:, 2],
                       self.seg_offset[seg] + frac * np.sqrt(self.len2[seg]) - self.extend_m)

    def distance_to(self, points: np.ndarray, conductor: int) -> np.ndarray:
        """Distance of each point to one conductor."""
        sel = self.owner == conductor
        sub = ConductorSet.__new__(ConductorSet)
        sub.ids, sub.a, sub.b, sub.d, sub.len2 = [self.ids[conductor]], self.a[sel], self.b[sel], self.d[sel], self.len2[sel]
        sub.extend_m, sub.spans = self.extend_m, [self.spans[conductor]]
        sub.owner, sub.seg_offset = np.zeros(sel.sum(), int), self.seg_offset[sel]
        return sub.nearest(points).distance


def beyond_span(near: Nearest, conductors: ConductorSet) -> np.ndarray:
    """Points whose nearest point lies on an extension, past the modelled span."""
    ends = np.array([conductors.spans[int(c)][1] for c in near.conductor])
    return (near.along < 0.0) | (near.along > ends)
