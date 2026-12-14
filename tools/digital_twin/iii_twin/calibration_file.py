"""``twin calibrate``: the site calibration from several flights.

Per flight: the ground-contact vertical offset and the session offset (RTK
base survey-in: across the line and vertical). Pooled: the radar mount
rotation (one for all flights, each flight's offset refitted with it).
``--write`` stores the result in ``deployment/sites/<site>/calibration.yaml``
(schema ``iii.site-calibration/v1``), where ``twin`` and ``iii viz play`` read it.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path

import numpy as np
import yaml

from . import analyze, calibrate, rotations, site as site_mod
from .conductors import ConductorSet


def run(args) -> int:
    site = site_mod.load(Path(args.assets) if args.assets else None, world=args.world, site_name=args.site)
    conductors = ConductorSet.from_site(site)
    flights, per_flight = [], {}
    prior, prior_flight = None, ""
    for name in args.flights:
        path = analyze.resolve_flight(name)
        keep: dict = {}
        report = analyze.analyze(path, site=site, standing_height_m=args.standing_height, fit_radar=False,
                                 overview_dir=Path(args.overviews) if args.overviews else None, keep=keep,
                                 use_site_calibration=False)
        row = {"profile": report["profile"], "missions": report["missions"],
               "vertical_from_ground_m": report["vertical_from_ground"]["value"],
               "standing_height_m": report["vertical_from_ground"]["standing_height_m"],
               "session_offset": report.get("session_offset"),
               "session_offset_from_mapper": report.get("session_offset_from_mapper"),
               "vertical_offset_m": report["vertical_offset_m"],
               "horizontal_offset_gazebo_xy_m": report["horizontal_offset_gazebo_xy_m"],
               "final_hover": report.get("final_hover"),
               "report": str((Path(report["output_dir"]) / "report.md").relative_to(site_mod.workspace_root())),
               "field_shift_gazebo_xy_m": report["field_shift_gazebo_xy_m"]}
        per_flight[report["flight"]] = row
        print(f"{report['flight']}: ground {row['vertical_from_ground_m']} m, session offset "
              f"{(row['session_offset'] or {}).get('gazebo_xyz_m')}", flush=True)
        if "traj" in keep and len(keep["radar_mm"]):
            flights.append(calibrate.RadarFlight(report["flight"], keep["radar_mm"], keep["radar_t"], keep["traj"]))
            row["bag_drone_to_mmwave"] = report.get("bag_drone_to_mmwave")
            # The physical mount is one; the config changed during the day. Start
            # from (and keep the lever arm of) the newest flight's configuration.
            if prior is None or report["flight"] > prior_flight:
                prior, prior_flight = keep["mount"], report["flight"]
    result = None
    jackknife = None
    if flights and prior is not None:
        result = calibrate.radar_mount(flights, conductors, prior, {f.name: (0.0, 0.0) for f in flights})
        print(json.dumps(result.as_dict(), indent=1), flush=True)
        if len(flights) >= 3:
            # Leave one flight out: the spread of the rotation is a realistic uncertainty
            # (the Jacobian's ignores correlated residuals).
            rows = []
            for left_out in flights:
                rest = [f for f in flights if f is not left_out]
                fit = calibrate.radar_mount(rest, conductors, prior, {f.name: (0.0, 0.0) for f in rest})
                rows.append({"without": left_out.name, "config_degrees": fit.as_dict()["config_degrees"],
                             "rotation_change_deg": [round(float(v), 3) for v in fit.rotation_change_deg]})
                print(f"  without {left_out.name}: {rows[-1]['config_degrees']}", flush=True)
            n = len(rows)
            for key in ("yaw", "pitch", "roll"):
                values = np.array([r["config_degrees"][key] for r in rows])
                rows_std = float(np.sqrt((n - 1) / n * np.sum((values - values.mean()) ** 2)))
                jackknife = (jackknife or {}) | {f"{key}_deg_sigma": round(rows_std, 3)}
            jackknife = {"sigma": jackknife, "fits": rows}
    document = summarize(site, per_flight, result, prior, prior_flight)
    if jackknife and "radar_mount" in document:
        document["radar_mount"]["leave_one_flight_out"] = jackknife
    print(yaml.safe_dump(document, sort_keys=False, width=110))
    if args.write:
        path = site_mod.calibration_path(site.name)
        path.parent.mkdir(parents=True, exist_ok=True)
        header = ("# Written by tools/digital_twin (twin calibrate --write). The real flights against the SIM\n"
                  "# site's true conductors; see tools/digital_twin/README.md for what each value means.\n")
        path.write_text(header + yaml.safe_dump(document, sort_keys=False, width=110))
        print(f"wrote {path}")
    return 0


def _stats(values) -> dict:
    v = np.array([x for x in values if x is not None and np.isfinite(x)], float)
    if len(v) == 0:
        return {"value": None, "sigma": None, "n": 0}
    return {"value": round(float(np.mean(v)), 4), "sigma": round(float(np.std(v, ddof=1)) if len(v) > 1 else None, 4)
            if len(v) > 1 else None, "n": int(len(v)), "per_flight": [round(float(x), 4) for x in v]}


def summarize(site, per_flight: dict, mount, prior, prior_flight: str = "") -> dict:
    offsets = {k: r["session_offset"] for k, r in per_flight.items() if r.get("session_offset")}
    across = [o["across_m"] for o in offsets.values()]
    vertical_total = [per_flight[k]["vertical_offset_m"] for k in offsets]
    ground = [r["vertical_from_ground_m"] for r in per_flight.values()]
    doc = {
        "schema": site_mod.CALIBRATION_SCHEMA,
        "site": site.name,
        "computed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "flights": sorted(per_flight),
        "conventions": {
            "vertical_offset_m": "Gazebo world height = PX4 AMSL altitude + vertical_offset_m (+ the world's elevation)",
            "horizontal_offset_gazebo_xy_m": ("added to every real position in the Gazebo world (x east, y north): "
                                              "minus the site file's field alignment, plus the residual across the line"),
            "session_offset": ("the RTK base survey-in shift of a session: across the line and vertical; along the "
                               "line it is unobservable from the conductors"),
        },
        "vertical_from_ground_contact_m": _stats(ground),
        "vertical_offset_m": _stats(vertical_total),
        "session_offset_across_m": _stats(across),
        "per_flight": per_flight,
    }
    shifts = [per_flight[k]["field_shift_gazebo_xy_m"] for k in per_flight]
    if offsets:
        normal = np.array(next(iter(offsets.values()))["line_normal_gazebo_xy"])
        mean_across = float(np.mean(across))
        field = np.array(shifts[0]) if shifts else np.zeros(2)
        doc["applies_to"] = sorted({per_flight[k]["profile"] for k in per_flight})
        doc["field_shift_gazebo_xy_m"] = [round(float(v), 4) for v in field]
        doc["residual_across_m"] = round(mean_across, 4)
        doc["horizontal_offset_gazebo_xy_m"] = [round(float(v), 4) for v in field + mean_across * normal]
    if mount is not None:
        doc["radar_mount"] = mount.as_dict() | {
            "bag_mount_xyz_yaw_pitch_roll": [round(float(v), 4) for v in (
                *prior[0], *rotations.matrix_to_rpy(prior[1])[::-1])],
            "prior_from_flight": prior_flight,
            "note": "pooled over the flights; the lever arm is the newest flight's (measured from the CG)",
        }
    return json.loads(json.dumps(doc, default=float))
