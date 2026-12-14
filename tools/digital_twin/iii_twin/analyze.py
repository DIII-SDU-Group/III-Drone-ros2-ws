"""``twin analyze``: one flight against the site truth (trajectory, calibrations, metrics)."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np
import yaml

from . import calibrate, geo, metrics, perception, rotations, site as site_mod, trajectory
from .conductors import ConductorSet

# The SIM drone model's origin sits on its skids; the real aircraft's PX4
# position is its centre of gravity. The radar is 0.295 m above the SIM
# model's skids and 0.037 m above the real CG (Configuration's CG-based
# /tf/drone_to_mmwave), so the CG stands 0.258 m above the ground if the SIM
# model's radar height matches the aircraft. Override with --standing-height.
REAL_STANDING_HEIGHT_M = 0.295 - 0.037
DEFAULT_STANDING_HEIGHT_M = {"sim": 0.0, "hil": 0.0, "real": REAL_STANDING_HEIGHT_M,
                             "opti_track": REAL_STANDING_HEIGHT_M}
SESSION_OFFSET_PROFILES = ("real",)
GRIPPER_OFFSET_Z_M = {"sim": 0.40, "hil": 0.40, "real": 0.13, "opti_track": 0.13}


@dataclass
class Flight:
    path: Path
    profile: str
    meta: dict

    @property
    def id(self) -> str:
        return self.path.name

    @classmethod
    def open(cls, path: Path) -> "Flight":
        path = Path(path)
        meta = yaml.safe_load((path / "flight.yaml").read_text()) if (path / "flight.yaml").is_file() else {}
        profile = str(meta.get("profile") or path.parent.parent.name)
        return cls(path, profile, meta or {})


def resolve_flight(name: str) -> Path:
    path = Path(name)
    if path.is_dir():
        return path.resolve()
    root = site_mod.workspace_root()
    candidates = []
    for base in (root / "flight-data", Path(root).resolve().parent.parent / "flight-data"):
        candidates += list(base.glob(f"*/*/{name}*"))
    try:
        import subprocess
        common = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-common-dir"], capture_output=True,
                                text=True, check=True).stdout.strip()
        candidates += list(((root / common).resolve().parent / "flight-data").glob(f"*/*/{name}*"))
    except Exception:
        pass
    candidates = sorted({c.resolve() for c in candidates if (c / "flight.yaml").is_file()})
    if len(candidates) != 1:
        raise SystemExit(f"flight {name!r}: {'not found' if not candidates else 'ambiguous: ' + ', '.join(map(str, candidates))}")
    return candidates[0]


def output_dir(flight: Flight, out: Path | None) -> Path:
    if out:
        return Path(out)
    root = site_mod.workspace_root()
    return root / "log" / "twin" / flight.profile / flight.id


def analyze(flight_path: Path, *, site: site_mod.Site | None = None, standing_height_m: float | None = None,
            vertical_offset_m: float | None = None, horizontal_offset_m=None, fit_radar: bool = True,
            out: Path | None = None, overview_dir: Path | None = None, planned_below_m: float = 1.5,
            keep: dict | None = None, use_site_calibration: bool = True) -> dict:
    """``keep``: filled with the trajectory and radar returns (for the pooled calibration)."""
    flight = Flight.open(flight_path)
    if site is None:
        site = site_mod.load()
    alignment = site_mod.apply_shared_truth(site)
    field_shift = site_mod.field_shift_gazebo_xy(alignment, flight.profile)
    conductors = ConductorSet.from_site(site)
    cal = site_mod.read_calibration(site.name) if use_site_calibration else {}
    if flight.profile not in cal.get("applies_to", []):
        cal = {}  # a site calibration of real flights says nothing about a SIM flight
    standing = standing_height_m if standing_height_m is not None else DEFAULT_STANDING_HEIGHT_M.get(flight.profile, 0.2)
    report: dict = {"flight": flight.id, "profile": flight.profile, "path": str(flight.path),
                    "missions": flight.meta.get("missions") or [], "site": site.name,
                    "field_alignment": alignment, "field_shift_gazebo_xy_m": [float(v) for v in field_shift]}

    samples = trajectory.read_px4(flight.path)
    traj0 = trajectory.build(samples, site.frame, horizontal_offset_m=field_shift)
    report["px4_to_ros_offset_s"] = traj0.px4_to_ros_offset_ns / 1e9
    report["origins"] = [{"ref_timestamp_us": o.ref_timestamp_us, "ref_lat": o.ref_lat_deg, "ref_lon": o.ref_lon_deg,
                          "ref_alt": o.ref_alt_m,
                          "gazebo_xyz_at_offset_0": [round(float(v), 3) for v in
                                                     site.frame.from_geodetic(o.ref_lat_deg, o.ref_lon_deg, o.ref_alt_m)]}
                         for o in traj0.origins]
    # (a) vertical: from the ground contact.
    v_ground, segments = calibrate.vertical_from_ground(traj0, site, standing)
    report["vertical_from_ground"] = v_ground.as_dict() | {"segments": segments, "standing_height_m": standing}
    if vertical_offset_m is None:
        vertical_offset_m = cal.get("vertical_offset_m", {}).get("value") if isinstance(cal.get("vertical_offset_m"), dict) else None
    if vertical_offset_m is None:
        vertical_offset_m = v_ground.value if np.isfinite(v_ground.value) else 0.0
        report["vertical_offset_source"] = "this flight's ground contact"
    else:
        report["vertical_offset_source"] = "given or site calibration"
    # Only real flights have an RTK session (base survey-in) offset; SIM and HIL
    # positions are the simulator's own.
    session_given = horizontal_offset_m is not None or flight.profile not in SESSION_OFFSET_PROFILES
    if horizontal_offset_m is None:
        h = cal.get("horizontal_offset_gazebo_xy_m") if flight.profile in cal.get("applies_to", ["real"]) else None
        horizontal_offset_m = h if isinstance(h, list) else tuple(field_shift)
        session_given = session_given or isinstance(h, list)
    traj = trajectory.build(samples, site.frame, vertical_offset_m=vertical_offset_m,
                            horizontal_offset_m=horizontal_offset_m)
    per = perception.read(flight.path)
    mount = per.static_tf.get(("drone", "mmwave"))

    # (b) The session offset (RTK base survey-in): across the line and vertical.
    # The mapper's lines find the basin (few outliers, a unique minimum); the
    # raw radar returns refine the value (independent of the mapper).
    if not session_given:
        lines_gz, radar_anchor = np.zeros((0, 3)), np.zeros((0, 3))
        if len(per.lines.t_ns):
            ok_l = traj.covers(per.lines.t_ns)
            lines_gz = perception.to_gazebo(per.lines.position[ok_l], np.array(per.lines.frame)[ok_l],
                                            per.lines.t_ns[ok_l], traj, site.frame, per.static_tf)
            lines_gz = lines_gz[np.all(np.isfinite(lines_gz), axis=1)]
        if len(per.radar.points) and mount is not None:
            rt = per.radar.point_times()
            inside = traj.covers(rt)
            radar_anchor = perception.radar_to_gazebo(per.radar.points[inside], rt[inside], traj, mount)
        chosen = None
        # The field alignment already places the site; the residual is small, so
        # search +-2 m only (a wider search can lock onto a neighbouring conductor).
        span = dict(span_across=(-2.0, 2.0), span_vertical=(-2.0, 2.0))
        if len(lines_gz) > 50:
            from_lines = calibrate.session_offset(lines_gz, conductors, **span)
            report["session_offset_from_mapper"] = from_lines.as_dict()
            chosen = from_lines
        if len(radar_anchor) > 200:
            start = (chosen.across_m, chosen.vertical_m) if chosen is not None else None
            from_radar = calibrate.session_offset(radar_anchor, conductors, start=start, **span)
            report["session_offset_from_radar"] = from_radar.as_dict()
            if chosen is None or np.hypot(from_radar.across_m - chosen.across_m,
                                          from_radar.vertical_m - chosen.vertical_m) < 0.5:
                chosen = from_radar
        if chosen is not None:
            report["session_offset"] = chosen.as_dict() | {
                "source": "radar returns" if "session_offset_from_radar" in report and chosen is not None
                and report["session_offset_from_radar"]["across_m"] == round(chosen.across_m, 4) else "mapper lines",
                "vertical_before_m": round(float(vertical_offset_m), 4)}
            vertical_offset_m = float(vertical_offset_m) + chosen.vertical_m
            horizontal_offset_m = tuple(float(v) for v in field_shift + chosen.gazebo_xyz[:2])
            traj = trajectory.build(samples, site.frame, vertical_offset_m=vertical_offset_m,
                                    horizontal_offset_m=horizontal_offset_m)
    report["vertical_offset_m"] = round(float(vertical_offset_m), 4)
    report["horizontal_offset_gazebo_xy_m"] = [round(float(v), 4) for v in horizontal_offset_m]
    report["trajectory"] = {
        "samples": int(len(traj.t_ns)), "duration_s": round((traj.t_ns[-1] - traj.t_ns[0]) / 1e9, 1),
        "origins": len(traj.origins),
        "max_height_above_start_m": round(float(traj.position[:, 2].max() - traj.position[0, 2]), 2),
        "gazebo_bbox": [[round(float(v), 2) for v in traj.position.min(axis=0)],
                        [round(float(v), 2) for v in traj.position.max(axis=0)]],
    }
    truth = ground_truth_check(flight.path, traj)
    if truth:
        report["sim_ground_truth"] = truth
    gps = samples.gps
    if len(gps["lat"]):
        report["gnss"] = {"fix_types": sorted({int(v) for v in gps["fix_type"]}),
                          "rtk_fixed_fraction": round(float(np.mean(gps["fix_type"] == 6)), 3),
                          "eph_median_m": round(float(np.median(gps["eph"])), 3),
                          "alt_msl_minus_ellipsoid_m": round(float(np.median(gps["alt_msl"] - gps["alt_ellipsoid"])), 3)}

    report["topics_present"] = {k: k in per.topic_names for k in
                                (perception.RADAR, perception.MAPPER_POINTS, perception.MAPPER_LINES, perception.PL_DIR,
                                 perception.OVERVIEW_POINTS)}
    report["camera_images_recorded"] = any(("image" in t and "camera_info" not in t) for t in per.topic_names)
    if mount is not None:
        roll, pitch, yaw = rotations.matrix_to_rpy(mount[1])
        report["bag_drone_to_mmwave"] = {"xyz": [round(float(v), 4) for v in mount[0]],
                                         "yaw_pitch_roll_deg": [round(float(np.degrees(v)), 2) for v in (yaw, pitch, roll)]}

    # Overviews: the stored one the provider published, and the RTK file if given.
    overview_gz = np.zeros((0, 3))
    if len(per.overview.points) and per.overview_origins:
        last_origin = per.overview_origins[-1][1]
        sel = per.overview.scan == per.overview.scan.max()
        overview_gz = perception.origin_to_gazebo(per.overview.points[sel], last_origin, traj, site.frame)
    if overview_dir:
        overview_gz = np.vstack([overview_gz, overview_file_points(Path(overview_dir), site, traj)]) \
            if len(overview_gz) else overview_file_points(Path(overview_dir), site, traj)
    if len(overview_gz):
        near = conductors.nearest(overview_gz)
        report["overview_vs_truth"] = {
            "points": int(len(overview_gz)),
            "per_point": [{"conductor": conductors.ids[int(c)], "distance_m": round(float(d), 3),
                           "lateral_m": round(float(l), 3), "vertical_m": round(float(v), 3)}
                          for c, d, l, v in zip(near.conductor, near.distance, near.lateral, near.vertical)],
        }
        report["vertical_from_overview"] = calibrate.vertical_from_conductors(overview_gz, conductors).as_dict()
        report["horizontal_from_overview"] = calibrate.horizontal_from_lines(overview_gz, conductors)

    # Mapper lines.
    lines = per.lines
    if len(lines.t_ns):
        frames = np.array(lines.frame)
        pos_gz = perception.to_gazebo(lines.position, frames, lines.t_ns, traj, site.frame, per.static_tf)
        dir_gz = perception.directions_to_gazebo(metrics.line_direction(lines.quat), frames, lines.t_ns, traj,
                                                 site.frame, per.static_tf)
        ok = np.all(np.isfinite(pos_gz), axis=1) & traj.covers(lines.t_ns)
        errs = metrics.line_errors(lines.t_ns[ok], lines.id[ok], pos_gz[ok], dir_gz[ok], conductors, lines.in_fov[ok])
        report["mapper_lines"] = errs["per_line"]
        report["mapper_lines_overall"] = errs["overall"]
        report["mapper_line_frames"] = sorted(set(lines.frame))
        report["vertical_from_mapper"] = calibrate.vertical_from_conductors(pos_gz[ok], conductors).as_dict()
        report["horizontal_from_mapper"] = calibrate.horizontal_from_lines(pos_gz[ok], conductors)
        line_rows = errs["rows"]
    else:
        line_rows, pos_gz, ok = [], np.zeros((0, 3)), np.zeros(0, bool)

    # Radar.
    radar_gz = np.zeros((0, 3))
    radar_t = np.zeros(0, np.int64)
    if len(per.radar.points) and mount is not None:
        radar_t = per.radar.point_times()
        inside = traj.covers(radar_t)
        radar_t = radar_t[inside]
        radar_mm = per.radar.points[inside]
        radar_gz = perception.radar_to_gazebo(radar_mm, radar_t, traj, mount)
        if keep is not None:
            keep.update(traj=traj, radar_mm=radar_mm, radar_t=radar_t, mount=mount, samples=samples)
        near = conductors.nearest(radar_gz)
        report["radar"] = {"points": int(len(radar_gz)), "scans": int(len(per.radar.t_ns)),
                           "within_0.3m_of_a_conductor": int(np.sum(near.distance < 0.3)),
                           "within_1.0m": int(np.sum(near.distance < 1.0)),
                           "median_distance_of_near_points_m": round(float(np.median(near.distance[near.distance < 1.0])), 3)
                           if np.any(near.distance < 1.0) else None}
        if fit_radar and np.sum(near.distance < 0.8) > 200:
            # The trajectory already carries this flight's session offset: refit it from 0 with the rotation.
            result = calibrate.radar_mount([calibrate.RadarFlight(flight.id, radar_mm, radar_t, traj)], conductors,
                                           mount, {flight.id: (0.0, 0.0)})
            report["radar_mount_fit"] = result.as_dict()

    if len(line_rows):
        report["duplicates_and_misses"] = {k: v for k, v in metrics.duplicates_and_misses(
            lines.t_ns[ok], pos_gz[ok], conductors, radar_t, radar_gz).items() if k != "timeline"}
    p2 = any("approach" in m for m in report["missions"])
    hover = metrics.final_hover(traj, conductors, planned_below_m=planned_below_m,
                                gripper_offset_z_m=GRIPPER_OFFSET_Z_M.get(flight.profile, 0.13))
    if hover:
        hover["is_p2_flight"] = p2
        # The same hover with the ground-contact datum only (independent of perception).
        if np.isfinite(v_ground.value):
            traj_g = trajectory.build(samples, site.frame, vertical_offset_m=v_ground.value,
                                      horizontal_offset_m=traj.horizontal_offset_m[:2])
            hover_g = metrics.final_hover(traj_g, conductors, planned_below_m=planned_below_m,
                                          gripper_offset_z_m=GRIPPER_OFFSET_Z_M.get(flight.profile, 0.13))
            if hover_g:
                hover["below_m_ground_datum"] = hover_g["below_m_median"]
        # And below the mapper's own line at the time (what the aircraft perceived).
        if len(lines.t_ns):
            win = ok & (lines.t_ns >= hover["t_start_ns"]) & (lines.t_ns <= hover["t_end_ns"])
            if np.any(win):
                pos_d, _ = traj.at(lines.t_ns[win])
                rel = pos_gz[win] - pos_d
                horiz = np.hypot(rel[:, 0], rel[:, 1])
                above = rel[:, 2] > 0
                if np.any(above):
                    pick = np.where(above, horiz, np.inf)
                    # per message: the line above with the smallest horizontal distance
                    rows = {}
                    for t, d_h, dz, ok_a in zip(lines.t_ns[win], horiz, rel[:, 2], above):
                        if ok_a and (t not in rows or d_h < rows[t][0]):
                            rows[t] = (d_h, dz)
                    dz = np.array([v[1] for v in rows.values()])
                    hover["below_perceived_line_m_median"] = round(float(np.median(dz)), 3)
                    hover["perceived_line_lateral_m_median"] = round(float(np.median([v[0] for v in rows.values()])), 3)
        report["final_hover"] = hover

    out_dir = output_dir(flight, out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(json.dumps(report, indent=2, default=float))
    if line_rows:
        (out_dir / "line_errors.jsonl").write_text("\n".join(json.dumps(r) for r in line_rows) + "\n")
    np.savez_compressed(out_dir / "trajectory.npz", t_ns=traj.t_ns, position=traj.position, quat=traj.quat,
                        landed=traj.landed, vertical_offset_m=traj.vertical_offset_m,
                        horizontal_offset_m=traj.horizontal_offset_m)
    try:
        from . import plots
        plots.flight_plots(out_dir, site, traj, conductors, line_rows, radar_gz, overview_gz, report)
    except Exception as exc:  # plots never fail the analysis
        report["plots_error"] = str(exc)
    (out_dir / "report.md").write_text(render_markdown(report))
    report["output_dir"] = str(out_dir)
    return report


def overview_file_points(directory: Path, site, traj) -> np.ndarray:
    """The stored powerline overview file's line positions (WGS84 AMSL) in the Gazebo world."""
    path = directory / "powerline_overview.yaml"
    if not path.is_file():
        return np.zeros((0, 3))
    data = yaml.safe_load(path.read_text())
    pts = [(l["position"]["latitude_deg"], l["position"]["longitude_deg"], l["position"]["altitude_m"])
           for l in data.get("lines", [])]
    if not pts:
        return np.zeros((0, 3))
    lat, lon, alt = np.array(pts).T
    out = site.frame.from_geodetic(lat, lon, alt + traj.vertical_offset_m)
    out[:, :2] += traj.horizontal_offset_m[:2]
    return out


def render_markdown(report: dict) -> str:
    lines = [f"# Twin analysis: {report['flight']} ({report['profile']})", ""]
    lines.append(f"Missions: {', '.join(report['missions']) or 'none'}. Trajectory: "
                 f"{report['trajectory']['samples']} samples, {report['trajectory']['duration_s']} s, "
                 f"{report['trajectory']['origins']} EKF origin(s).")
    vg = report.get("vertical_from_ground", {})
    lines += ["", "## Calibration", "",
              f"- Vertical offset used: {report['vertical_offset_m']} m (ground contact, plus the session offset's vertical part).",
              f"- From the ground contact: {vg.get('value')} ± {vg.get('sigma')} m "
              f"(standing height {vg.get('standing_height_m')} m, {vg.get('detail')})."]
    for key, label in (("session_offset_from_mapper", "mapper lines"), ("session_offset_from_radar", "radar returns")):
        if key in report:
            o = report[key]
            lines.append(f"- Session offset from {label}: across {o['across_m']} ± {o['sigma_across_m']} m, vertical "
                         f"{o['vertical_m']} ± {o['sigma_vertical_m']} m (RMS {o['rms_after_m']} m, {o['points']} points, "
                         f"runner-up minimum cost ratio {o['second_best_cost_ratio']}).")
    if "session_offset" in report:
        lines.append(f"- Session offset used ({report['session_offset']['source']}): Gazebo "
                     f"{report['session_offset']['gazebo_xyz_m']} m; along the line unobservable.")
    lines.append("- Residuals after the session offset (should be ~0):")
    for key, label in (("vertical_from_overview", "the stored overview"), ("vertical_from_mapper", "the mapper lines")):
        if key in report:
            lines.append(f"  - vertical, {label}: {report[key]['value']} ± {report[key]['sigma']} m ({report[key]['detail']}).")
    for key, label in (("horizontal_from_overview", "overview"), ("horizontal_from_mapper", "mapper")):
        if key in report and report[key].get("across_m") is not None:
            h = report[key]
            lines.append(f"  - across the line, {label}: {h['across_m']} ± {h['sigma_m']} m "
                         f"(spread {h['spread_m']} m, {h['n']} points).")
    if "radar_mount_fit" in report:
        r = report["radar_mount_fit"]
        lines.append(f"- Radar mount rotation fit ({'determined' if r['determined'] else 'NOT determined'}): "
                     f"[x, y, z, yaw, pitch, roll] = {r['config_xyz_yaw_pitch_roll']} (deg {r['config_degrees']}); "
                     f"change {r['rotation_change_from_bag_deg_rotvec_mmwave']} deg ± {r['sigma_rotation_deg']}; "
                     f"RMS {r['rms_before_m']} → {r['rms_after_m']} m over {r['points']} points; lever arm as measured.")
    if "bag_drone_to_mmwave" in report:
        lines.append(f"- Radar mount in the bag: {report['bag_drone_to_mmwave']}.")
    if "mapper_lines" in report:
        o = report.get("mapper_lines_overall", {})
        lines += ["", "## Mapper lines against the true conductors", "",
                  f"All line messages: median {o.get('distance_median_m')} m; in the field of view "
                  f"({o.get('in_fov_messages')} of {o.get('messages')}): median {o.get('distance_median_in_fov_m')} m, "
                  f"p90 {o.get('distance_p90_in_fov_m')} m; out of view (kept, not observed): median "
                  f"{o.get('distance_median_out_of_fov_m')} m.", "",
                  "| line id | conductor | messages | in view | median dist (m) | in view (m) | p95 (m) | lateral (m) | vertical (m) | dir err (deg) |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for line_id, row in sorted(report["mapper_lines"].items(), key=lambda kv: -kv[1]["messages"]):
            lines.append(f"| {line_id} | {row['conductor']} | {row['messages']} | {row['in_fov_fraction']} | "
                         f"{row['distance_median_m']} | {row['distance_median_in_fov_m']} | "
                         f"{row['distance_p95_m']} | {row['lateral_median_m']} | {row['vertical_median_m']} | "
                         f"{row['direction_error_median_deg']} |")
    if "duplicates_and_misses" in report:
        d = report["duplicates_and_misses"]
        lines += ["", f"Mapper messages: {d['messages']}; with duplicates: {d['duplicate_messages']} "
                      f"{d['duplicates']}; ghost lines: {d['ghost_lines']}; missed (radar saw it, no line): "
                      f"{d['missed']} of seen {d['seen_by_radar']}."]
    if "final_hover" in report:
        h = report["final_hover"]
        lines += ["", "## Final hover", "",
                  f"Under {h['conductor']} for {h['duration_s']} s: {h['below_m_median']} m below it "
                  f"(planned {h['planned_below_m']} m, error {h['below_error_m']} m), lateral {h['lateral_m_median']} m; "
                  f"gripper {h['gripper_below_m_median']} m below. With the ground-contact datum only: "
                  f"{h.get('below_m_ground_datum')} m below. Below the mapper's own line: "
                  f"{h.get('below_perceived_line_m_median')} m (lateral {h.get('perceived_line_lateral_m_median')} m)."]
    if "radar" in report:
        r = report["radar"]
        lines += ["", f"Radar: {r['points']} points in {r['scans']} scans; {r['within_0.3m_of_a_conductor']} within "
                      f"0.3 m of a true conductor."]
    lines += ["", f"Camera images recorded: {report.get('camera_images_recorded')}.", ""]
    return "\n".join(lines)


GROUND_TRUTH_ODOMETRY = "/simulation/ground_truth/drone/odometry"


def ground_truth_check(flight_path: Path, traj) -> dict | None:
    """SIM bags: the twin's trajectory against Gazebo's own pose of the drone (same receive clock)."""
    from . import bagio
    if GROUND_TRUTH_ODOMETRY not in bagio.topics(flight_path):
        return None
    t, pos, quat = [], [], []
    for m in bagio.read(flight_path, [GROUND_TRUTH_ODOMETRY]):
        if len(t) and m.recv_ns - t[-1] < 20_000_000:
            continue  # 50 Hz is plenty
        p, q = m.msg.pose.pose.position, m.msg.pose.pose.orientation
        t.append(m.recv_ns)
        pos.append((p.x, p.y, p.z))
        quat.append((q.w, q.x, q.y, q.z))
    t, pos = np.array(t, np.int64), np.array(pos)
    inside = traj.covers(t)
    if not np.any(inside):
        return None
    est, rot = traj.at(t[inside])
    err = est - pos[inside]
    yaw_true = np.array([rotations.matrix_to_rpy(r)[2] for r in rotations.quat_to_matrix(np.array(quat)[inside])])
    yaw_est = np.array([rotations.matrix_to_rpy(r)[2] for r in rot])
    yaw_err = np.degrees(np.angle(np.exp(1j * (yaw_est - yaw_true))))
    return {"samples": int(inside.sum()),
            "position_error_median_xyz_m": [round(float(v), 4) for v in np.median(err, axis=0)],
            "position_error_p95_m": round(float(np.percentile(np.linalg.norm(err, axis=1), 95)), 4),
            "horizontal_error_median_m": round(float(np.median(np.hypot(err[:, 0], err[:, 1]))), 4),
            "yaw_error_median_deg": round(float(np.median(yaw_err)), 3),
            "max_distance_from_origin_m": round(float(np.max(np.linalg.norm(pos[inside][:, :2], axis=1))), 1)}
