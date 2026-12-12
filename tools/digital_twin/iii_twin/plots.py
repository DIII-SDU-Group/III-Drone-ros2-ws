"""Figures for a flight analysis (matplotlib, Agg)."""

from __future__ import annotations

from pathlib import Path

import numpy as np


def flight_plots(out_dir: Path, site, traj, conductors, line_rows, radar_gz, overview_gz, report) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(15, 6))
    for ax, (i, j, label) in zip(axes, ((0, 1, "top view (x east, y north)"), (0, 2, "side view (x east, z up)"))):
        for c in site.conductors:
            ax.plot(c.points[:, i], c.points[:, j], "k-", lw=1.5)
        for p in site.pylons:
            ax.plot(p.base[i], p.base[j] if j < 2 else p.top_z, "ks", ms=6)
        if len(radar_gz):
            sub = radar_gz[:: max(1, len(radar_gz) // 30000)]
            ax.plot(sub[:, i], sub[:, j], ".", ms=0.5, color="tab:orange", alpha=0.3, label="radar")
        ax.plot(traj.position[:, i], traj.position[:, j], "-", lw=0.8, color="tab:blue", label="aircraft")
        if len(overview_gz):
            ax.plot(overview_gz[:, i], overview_gz[:, j], "x", color="tab:red", ms=8, label="stored overview")
        ax.set_title(label)
        ax.set_aspect("equal")
        ax.grid(alpha=0.3)
    axes[0].legend(loc="best", fontsize=8)
    fig.suptitle(f"{report['flight']} in the SIM world (vertical offset {report['vertical_offset_m']} m)")
    fig.tight_layout()
    fig.savefig(out_dir / "overview.png", dpi=110)
    plt.close(fig)

    if line_rows:
        t0 = traj.t_ns[0]
        fig, axes = plt.subplots(3, 1, figsize=(13, 9), sharex=True)
        ids = sorted({r["line_id"] for r in line_rows})
        for line_id in ids:
            rows = [r for r in line_rows if r["line_id"] == line_id]
            t = (np.array([r["t_ns"] for r in rows]) - t0) / 1e9
            for ax, key in zip(axes, ("distance_m", "lateral_m", "vertical_m")):
                ax.plot(t, [r[key] for r in rows], ".", ms=2, label=f"line {line_id} ({rows[0]['conductor']})")
        for ax, key in zip(axes, ("3D distance to nearest true conductor (m)", "lateral (m)", "vertical, + above (m)")):
            ax.set_ylabel(key)
            ax.grid(alpha=0.3)
        axes[0].legend(fontsize=7, ncol=4, markerscale=4)
        axes[-1].set_xlabel("time since the first pose (s)")
        fig.suptitle(f"{report['flight']}: mapper lines against the true conductors")
        fig.tight_layout()
        fig.savefig(out_dir / "line_errors.png", dpi=110)
        plt.close(fig)
