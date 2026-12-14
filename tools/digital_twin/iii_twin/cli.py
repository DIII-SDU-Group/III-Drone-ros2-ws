"""``twin``: the digital-twin replay of real flights in the SIM world.

    twin site check                       the site truth (shared site file) against the SIM world
    twin analyze <flight> [...]           calibrations and perception metrics of one flight
    twin calibrate <flight>... [--write]  the site calibration from several flights
    twin summary [--profile real]         the analysed flights' metrics as one table
    twin rviz <flight> [...]              the RViz twin (mesh, true lines, aircraft, perception)
    twin gazebo <flight> [...]            the Gazebo kinematic replay (start or restart)

A flight is a flight-record folder or an id (``2026-12-08_14-45-57Z``) under
the workspace's ``flight-data/<profile>/<date>/``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import numpy as np


def _site(args):
    from . import site
    return site.load(Path(args.assets) if getattr(args, "assets", None) else None, world=args.world,
                     site_name=args.site)


def cmd_site_check(args) -> int:
    from . import site
    s = _site(args)
    alignment = site.apply_shared_truth(s)
    print(f"site {s.name}: world {s.world}, Gazebo origin {s.frame.latitude_deg}, {s.frame.longitude_deg}, "
          f"elevation {s.frame.elevation_m} m; {len(s.conductors)} conductors and {len(s.pylons)} pylons from "
          f"{site.truth_path(s.name)} (agree with the world's conductors.yaml within 1 cm)")
    print(f"field alignment (real flights): {alignment or 'none'}")
    return 0


def cmd_analyze(args) -> int:
    from . import analyze
    report = analyze.analyze(
        analyze.resolve_flight(args.flight), site=_site(args), standing_height_m=args.standing_height,
        vertical_offset_m=args.vertical_offset,
        horizontal_offset_m=tuple(args.horizontal_offset) if args.horizontal_offset else None,
        fit_radar=not args.no_radar_fit, out=Path(args.out) if args.out else None,
        overview_dir=Path(args.overviews) if args.overviews else None)
    print(Path(report["output_dir"], "report.md").read_text())
    print(f"report: {report['output_dir']}/report.json")
    return 0


def cmd_calibrate(args) -> int:
    from . import calibration_file
    return calibration_file.run(args)


def cmd_summary(args) -> int:
    from . import summary
    return summary.run(args)


def cmd_rviz(args) -> int:
    from . import rviz_twin
    return rviz_twin.run(args)


def cmd_gazebo(args) -> int:
    from . import gz_replay
    return gz_replay.run(args)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="twin", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--site", default="hca")
    parser.add_argument("--world", default="hca_full_pylon_setup")
    parser.add_argument("--assets", help="Gazebo-simulation-assets folder (default: the workspace's)")
    sub = parser.add_subparsers(dest="command", required=True)

    s = sub.add_parser("site", help="the site truth file")
    s_sub = s.add_subparsers(dest="site_command", required=True)
    ex = s_sub.add_parser("check")
    ex.set_defaults(func=cmd_site_check)

    def flight_options(p):
        p.add_argument("--standing-height", type=float, help="body origin above the ground when standing (m)")
        p.add_argument("--vertical-offset", type=float, help="world height = PX4 AMSL + this (default: site calibration, else ground contact)")
        p.add_argument("--horizontal-offset", type=float, nargs=2, metavar=("X", "Y"))
        p.add_argument("--overviews", help="a folder with the RTK powerline_overview.yaml / pylon_overview.yaml")

    an = sub.add_parser("analyze", help="one flight's calibrations and perception metrics")
    an.add_argument("flight")
    flight_options(an)
    an.add_argument("--no-radar-fit", action="store_true")
    an.add_argument("--out")
    an.set_defaults(func=cmd_analyze)

    ca = sub.add_parser("calibrate", help="the site calibration from several flights")
    ca.add_argument("flights", nargs="+")
    flight_options(ca)
    ca.add_argument("--write", action="store_true", help="write deployment/sites/<site>/calibration.yaml")
    ca.set_defaults(func=cmd_calibrate)

    su = sub.add_parser("summary", help="the analysed flights' metrics as one table")
    su.add_argument("--profile", default="real")
    su.set_defaults(func=cmd_summary)

    rv = sub.add_parser("rviz", help="the RViz twin of a flight")
    rv.add_argument("flight")
    flight_options(rv)
    rv.add_argument("--rate", type=float, default=1.0)
    rv.add_argument("--start", type=float, default=0.0, help="seconds into the flight")
    rv.add_argument("--end", type=float)
    rv.add_argument("--loop", action="store_true")
    rv.add_argument("--radar-mount", choices=["bag", "calibrated"], default="bag")
    rv.add_argument("--no-rviz", action="store_true", help="publish only (RViz started elsewhere)")
    rv.set_defaults(func=cmd_rviz)

    gz = sub.add_parser("gazebo", help="the Gazebo kinematic replay of a flight")
    gz.add_argument("flight")
    flight_options(gz)
    gz.add_argument("--rate", type=float, default=1.0)
    gz.add_argument("--start", type=float, default=0.0)
    gz.add_argument("--end", type=float)
    gz.add_argument("--headless", action="store_true")
    gz.add_argument("--compare", action="store_true", help="record the simulated radar and compare it with the bag's")
    gz.add_argument("--stop", action="store_true", help="stop a running replay")
    gz.set_defaults(func=cmd_gazebo)

    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
