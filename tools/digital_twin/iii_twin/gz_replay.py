"""``twin gazebo``: the Gazebo kinematic replay of a real flight (no PX4, no flight physics).

Starts ``gz sim`` on a generated copy of the SIM world (the assets stay
untouched) with the SIM drone included as a *static* model, and moves it every
step to the recorded pose (``/world/<world>/set_pose``) on the flight's clock.
The drone's sensors (the radar plugin ``MmwaveConductorSensorPlugin`` and the
cable camera) then see the SIM world along the real trajectory.

Placement: the SIM model's origin is at its feet, the real pose is PX4's (the
centre of gravity), so the model is set ``CG_ABOVE_SIM_ORIGIN_M`` below it
along the body z axis: the SIM radar (0.295 m above the feet) then sits where
the real one did (0.037 m above the CG).

Isolation: its own gz partition (``GZ_PARTITION=iii_twin``) and ROS domain
(45, localhost), so a running SIM is not touched. ``--stop`` stops a replay;
starting one stops the previous replay first.

``--compare`` records the simulated radar and compares it with the bag's
radar along the same trajectory (``gazebo_compare.json`` and a figure in the
flight's twin output folder); it also saves a few cable-camera frames. The
real bags hold no camera images, so there is no camera comparison.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time
import xml.etree.ElementTree as ET

import numpy as np

from . import analyze, rotations, scene as scene_mod, site as site_mod

PARTITION = "iii_twin"
MODEL = "d4s_dc_drone"
MODEL_NAME = "twin_drone"
# The SIM model's origin (feet) to the real aircraft's PX4 reference (CG):
# the radar sits 0.295 m above the SIM origin and 0.037 m above the real CG.
CG_ABOVE_SIM_ORIGIN_M = 0.295 - 0.037
RUN_DIR = Path("/tmp/iii-twin/gazebo")
PID_FILE = RUN_DIR / "gz.pid"
STEP_HZ = 50.0


def _world_xml(site: site_mod.Site, start_pose: np.ndarray, headless: bool) -> str:
    """The SIM world with the drone added as a static model (and no GUI block when headless)."""
    tree = ET.parse(site.assets / "worlds" / f"{site.world}.sdf")
    world = tree.getroot().find("world")
    world.set("name", f"{site.world}_twin")
    if headless:
        for gui in world.findall("gui"):
            world.remove(gui)
    # No wind on a kinematic replay.
    for plugin in world.findall("plugin"):
        if plugin.get("name") == "gz::sim::systems::WindEffects":
            world.remove(plugin)
    # The model is embedded (its model.config names a file that is not there;
    # PX4 spawns model.sdf directly), renamed, static and posed.
    model = ET.parse(site.assets / "models" / MODEL / "model.sdf").getroot().find("model")
    model.set("name", MODEL_NAME)
    for old in model.findall("static") + model.findall("pose"):
        model.remove(old)
    ET.SubElement(model, "static").text = "true"
    ET.SubElement(model, "pose").text = " ".join(f"{v:.6f}" for v in start_pose)
    world.append(model)
    return ET.tostring(tree.getroot(), encoding="unicode")


def _environment(site: site_mod.Site) -> dict:
    env = dict(os.environ)
    env["GZ_PARTITION"] = PARTITION
    env["GZ_SIM_RESOURCE_PATH"] = ":".join([str(site.assets / "models"), str(site.assets / "world_models"),
                                            env.get("GZ_SIM_RESOURCE_PATH", "")])
    install = Path("/home/iii/ws/install/iii_drone_simulation/lib")
    env["GZ_SIM_SYSTEM_PLUGIN_PATH"] = ":".join([str(install), env.get("GZ_SIM_SYSTEM_PLUGIN_PATH", "")])
    env.setdefault("ROS_DOMAIN_ID", "45")
    env.setdefault("ROS_AUTOMATIC_DISCOVERY_RANGE", "LOCALHOST")
    return env


def stop() -> bool:
    stopped = False
    if PID_FILE.is_file():
        try:
            pgid = int(PID_FILE.read_text().strip())
            os.killpg(pgid, signal.SIGINT)
            for _ in range(50):
                time.sleep(0.1)
                os.killpg(pgid, 0)
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, ValueError):
            pass
        stopped = True
        PID_FILE.unlink(missing_ok=True)
    return stopped


def _base_pose(pos: np.ndarray, rot: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The SIM model origin's pose for an aircraft (CG) pose."""
    return pos - rot @ np.array([0.0, 0.0, CG_ABOVE_SIM_ORIGIN_M]), rot


class GzPoser:
    def __init__(self, world: str):
        from gz.transport13 import Node
        from gz.msgs10.pose_pb2 import Pose
        from gz.msgs10.boolean_pb2 import Boolean

        self.node = Node()
        self.Pose, self.Boolean = Pose, Boolean
        self.service = f"/world/{world}/set_pose"

    def wait(self, timeout_s: float = 60.0) -> bool:
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            if self.service in (self.node.service_list() or []):
                return True
            time.sleep(0.5)
        return False

    def set(self, pos: np.ndarray, rot: np.ndarray) -> bool:
        req = self.Pose()
        req.name = MODEL_NAME
        req.position.x, req.position.y, req.position.z = map(float, pos)
        q = rotations.matrix_to_quat(rot)
        req.orientation.w, req.orientation.x, req.orientation.y, req.orientation.z = map(float, q)
        ok, reply = self.node.request(self.service, req, self.Pose, self.Boolean, 200)
        return bool(ok and reply.data)


def run(args) -> int:
    if args.stop:
        print("stopped the Gazebo replay" if stop() else "no Gazebo replay was running")
        return 0
    stop()
    scene = scene_mod.load(args.flight, standing_height_m=args.standing_height, vertical_offset_m=args.vertical_offset,
                           horizontal_offset_m=tuple(args.horizontal_offset) if args.horizontal_offset else None,
                           overviews=Path(args.overviews) if args.overviews else None)
    site = scene.site
    t_start = scene.t0 + int(args.start * 1e9)
    t_end = min(scene.t1, scene.t0 + int(args.end * 1e9)) if args.end else scene.t1
    pos0, rot0 = scene.traj.at(np.array([t_start]))
    base0, _ = _base_pose(pos0[0], rot0[0])
    rpy0 = rotations.matrix_to_rpy(rot0[0])
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    world_file = RUN_DIR / f"{site.world}_twin.sdf"
    world_file.write_text(_world_xml(site, np.array([*base0, *rpy0]), args.headless))
    env = _environment(site)
    command = ["gz", "sim", "-r", str(world_file)]
    if args.headless:
        command[2:2] = ["-s", "--headless-rendering"]
    log = open(RUN_DIR / "gz.log", "w")
    gz = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    PID_FILE.write_text(str(gz.pid))
    os.environ["GZ_PARTITION"] = PARTITION
    poser = GzPoser(f"{site.world}_twin")
    if not poser.wait():
        print(f"gz sim did not offer {poser.service}; see {RUN_DIR / 'gz.log'}")
        stop()
        return 1
    print(f"Gazebo replay of {scene.flight.id}: {site.world}_twin (partition {PARTITION}), "
          f"{(t_end - t_start) / 1e9:.0f} s at x{args.rate:g}; stop with: twin gazebo {args.flight} --stop", flush=True)

    def interrupt(signum, frame):  # the launcher's stop: end the replay and its gz sim
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    recorder = RadarRecorder(env) if args.compare else None
    wall0 = time.monotonic()
    t = t_start
    stamps = []
    try:
        while t <= t_end and gz.poll() is None:
            pos, rot = scene.traj.at(np.array([t]))
            base, r = _base_pose(pos[0], rot[0])
            poser.set(base, r)
            stamps.append((time.monotonic(), t))
            if recorder is not None:
                recorder.spin()
            elapsed = time.monotonic() - wall0
            t = t_start + int(elapsed * args.rate * 1e9)
            time.sleep(max(0.0, 1.0 / STEP_HZ - (time.monotonic() - wall0 - elapsed)))
    except KeyboardInterrupt:
        stop()
        return 130
    result = 0
    if recorder is not None:
        recorder.spin(1.0)
        out = analyze.output_dir(scene.flight, None)
        report = compare(scene, recorder, np.array(stamps), t_start, t)
        out.mkdir(parents=True, exist_ok=True)
        (out / "gazebo_compare.json").write_text(json.dumps(report, indent=2))
        recorder.save_frames(out)
        print(json.dumps({k: v for k, v in report.items() if k != "per_window"}, indent=1))
        print(f"written: {out / 'gazebo_compare.json'}")
        recorder.close()
    if args.compare or args.headless:
        stop()
    return result


class RadarRecorder:
    """The simulated radar and cable-camera frames, from gz transport (the SIM
    bridges them to ROS; here they are read where the plugin publishes them)."""

    def __init__(self, env: dict):
        from gz.transport13 import Node as GzNode
        from gz.msgs10.image_pb2 import Image
        from gz.msgs10.pointcloud_packed_pb2 import PointCloudPacked
        import threading

        self.lock = threading.Lock()
        self.scans: list[tuple[float, np.ndarray]] = []
        self.frames: list[tuple[float, object]] = []
        self.gz = GzNode()
        self.gz.subscribe(PointCloudPacked, "/sensor/mmwave/points", self._radar)
        self.gz.subscribe(Image, "/sensor/cable_camera/image_raw", self._image)

    def _radar(self, msg) -> None:
        fields = {f.name: f.offset for f in msg.field}
        n = msg.width * msg.height
        if n == 0 or not {"x", "y", "z"} <= set(fields):
            pts = np.zeros((0, 3))
        else:
            raw = np.frombuffer(msg.data, np.uint8).reshape(n, msg.point_step)
            pts = np.stack([raw[:, fields[k]:fields[k] + 4].copy().view(np.float32)[:, 0] for k in "xyz"], 1)
            pts = pts.astype(float)
        with self.lock:
            self.scans.append((time.monotonic(), pts))

    def _image(self, msg) -> None:
        with self.lock:
            if not self.frames or time.monotonic() - self.frames[-1][0] > 10.0:
                self.frames.append((time.monotonic(), msg))

    def spin(self, seconds: float = 0.0) -> None:
        """gz transport delivers in its own threads; only wait."""
        if seconds > 0:
            time.sleep(seconds)

    def save_frames(self, out: Path) -> None:
        try:
            from PIL import Image as PilImage
        except ImportError:
            return
        for k, (_, msg) in enumerate(self.frames[:12]):
            data = np.frombuffer(msg.data, np.uint8)
            if len(data) != msg.width * msg.height * 3:
                continue
            PilImage.fromarray(data.reshape(msg.height, msg.width, 3)).save(out / f"gazebo_camera_{k:02d}.png")

    def close(self) -> None:
        pass


def compare(scene: scene_mod.Scene, recorder: RadarRecorder, stamps: np.ndarray, t_start: int, t_end: int) -> dict:
    """The simulated radar against the bag's along the same trajectory (both in the Gazebo world)."""
    from .conductors import ConductorSet
    conductors: ConductorSet = scene.conductors
    sensor = site_sensor_pose(scene.site)
    wall, flight_t = stamps[:, 0], stamps[:, 1]
    sim_t, sim_pts = [], []
    with recorder.lock:
        scans = list(recorder.scans)
    for w, pts in scans:
        if len(pts) == 0:
            continue
        t = int(np.interp(w, wall, flight_t))
        pos, rot = scene.traj.at(np.array([t]))
        base, r = _base_pose(pos[0], rot[0])
        world = (pts @ sensor[1].T + sensor[0]) @ r.T + base
        sim_t.append(np.full(len(world), t, np.int64))
        sim_pts.append(world)
    sim_t = np.concatenate(sim_t) if sim_t else np.zeros(0, np.int64)
    sim_pts = np.concatenate(sim_pts) if sim_pts else np.zeros((0, 3))
    sel = (scene.radar_t >= t_start) & (scene.radar_t <= t_end)
    real_t, real_pts = scene.radar_t[sel], scene.radar_gz[sel]

    def summary(t, pts, scans):
        if len(pts) == 0:
            return {"points": 0}
        near = conductors.nearest(pts)
        seen = {conductors.ids[c]: int(np.sum((near.conductor == c) & (near.distance < 0.3)))
                for c in range(len(conductors.ids))}
        return {"points": int(len(pts)), "scans": int(scans), "points_per_scan": round(len(pts) / max(scans, 1), 2),
                "within_0.15m": round(float(np.mean(near.distance < 0.15)), 3),
                "within_0.3m": round(float(np.mean(near.distance < 0.3)), 3),
                "median_distance_near_m": round(float(np.median(near.distance[near.distance < 0.3])), 3)
                if np.any(near.distance < 0.3) else None,
                "returns_per_conductor": seen}

    real_scans = int(len(np.unique(real_t)))
    sim_scans = len(scans)
    report = {"flight": scene.flight.id, "window_s": [round((t_start - scene.t0) / 1e9, 1), round((t_end - scene.t0) / 1e9, 1)],
              "real": summary(real_t, real_pts, real_scans), "simulated": summary(sim_t, sim_pts, sim_scans),
              "per_window": []}
    # Which conductors each radar returns from, per 1 s window: agreement of the two.
    agree, total = 0, 0
    for w0 in range(t_start, t_end, 1_000_000_000):
        def seen(t, pts):
            m = (t >= w0) & (t < w0 + 1_000_000_000)
            if not np.any(m):
                return set()
            near = conductors.nearest(pts[m])
            return {conductors.ids[c] for c in np.unique(near.conductor[near.distance < 0.3])}
        a, b = seen(real_t, real_pts), seen(sim_t, sim_pts)
        if a or b:
            total += 1
            agree += int(a == b)
            report["per_window"].append({"t_s": round((w0 - scene.t0) / 1e9, 1), "real": sorted(a), "simulated": sorted(b)})
    report["same_conductors_seen_fraction"] = round(agree / total, 3) if total else None
    if len(sim_pts) and len(real_pts):
        # Chamfer-style: each real conductor return to the nearest simulated return of the same second.
        d = []
        for w0 in range(t_start, t_end, 1_000_000_000):
            mr = (real_t >= w0) & (real_t < w0 + 1_000_000_000)
            ms = (sim_t >= w0) & (sim_t < w0 + 1_000_000_000)
            if np.any(mr) and np.any(ms):
                rp = real_pts[mr]
                rp = rp[conductors.nearest(rp).distance < 0.3]
                if len(rp):
                    sp = sim_pts[ms]
                    dd = np.sqrt(((rp[:, None, :] - sp[None, :, :]) ** 2).sum(-1)).min(1)
                    d.append(dd)
        if d:
            d = np.concatenate(d)
            report["real_to_simulated_m"] = {"median": round(float(np.median(d)), 3),
                                             "p90": round(float(np.percentile(d, 90)), 3), "n": int(len(d))}
    return report


def site_sensor_pose(site: site_mod.Site) -> tuple[np.ndarray, np.ndarray]:
    """The SIM radar's pose in the drone model (model.sdf ``sensor_pose``: x y z roll pitch yaw)."""
    text = (site.assets / "models" / MODEL / "model.sdf").read_text()
    match = re.search(r"MmwaveConductorSensorPlugin.*?<sensor_pose>([^<]+)</sensor_pose>", text, re.S)
    x, y, z, roll, pitch, yaw = (float(v) for v in match.group(1).split())
    return np.array([x, y, z]), rotations.rpy_to_matrix(roll, pitch, yaw)
