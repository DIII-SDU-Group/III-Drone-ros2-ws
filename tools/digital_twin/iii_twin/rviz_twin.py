"""``twin rviz``: the RViz twin of a real flight in the SIM world (fixed frame ``gz_world``).

Publishes, from memory, on the flight's own clock scaled by ``--rate``:

- ``/twin/world``: the SIM world mesh (photogrammetry, pylons, satellite ground);
- ``/twin/truth``: the true conductors (yellow) and pylons (grey), labelled;
- ``/twin/overview``: the stored RTK overview lines (cyan) and pylon captures (magenta);
- TF ``gz_world -> twin_drone -> twin_mmwave`` and ``/twin/aircraft`` (the drone model);
- ``/twin/trail``: the flown path;
- ``/twin/radar``: radar returns of the last 0.5 s (``distance`` to the nearest true conductor);
- ``/twin/mapper_points``: the mapper's points of the last 0.5 s;
- ``/twin/mapper_lines``: the mapper's lines (6 m long) coloured by their distance to
  the truth: green < 0.25 m, yellow < 0.6 m, red beyond; labelled with id and error;
- ``/twin/pl_dir``: the line direction at the aircraft;
- ``/twin/caption``: flight, time, last timeline event, calibration, live errors.

Seek with ``ros2 topic pub --once /twin/seek std_msgs/msg/Float64 '{data: 120.0}'``
(seconds into the flight); pause and resume with ``/twin/pause`` (std_msgs/Bool).
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import signal
import subprocess
import time

import numpy as np

from . import rotations, scene as scene_mod

FRAME = "gz_world"
RADAR_WINDOW_NS = 500_000_000
TRAIL_SECONDS = 600.0


def _color(r, g, b, a=1.0):
    from std_msgs.msg import ColorRGBA
    return ColorRGBA(r=float(r), g=float(g), b=float(b), a=float(a))


def _point(p):
    from geometry_msgs.msg import Point
    return Point(x=float(p[0]), y=float(p[1]), z=float(p[2]))


def _cloud(header, points: np.ndarray, values: np.ndarray | None = None, name: str = "distance"):
    from sensor_msgs.msg import PointCloud2, PointField
    pts = np.asarray(points, np.float32).reshape(-1, 3)
    fields = [PointField(name=n, offset=4 * i, datatype=PointField.FLOAT32, count=1) for i, n in enumerate("xyz")]
    data = pts
    if values is not None:
        fields.append(PointField(name=name, offset=12, datatype=PointField.FLOAT32, count=1))
        data = np.hstack([pts, np.asarray(values, np.float32).reshape(-1, 1)])
    msg = PointCloud2(header=header, height=1, width=len(pts), fields=fields, is_bigendian=False,
                      point_step=4 * data.shape[1], row_step=4 * data.shape[1] * len(pts), is_dense=True)
    msg.data = data.astype(np.float32).tobytes()
    return msg


def _error_color(d: float):
    if d < 0.25:
        return _color(0.1, 0.9, 0.2)
    if d < 0.6:
        return _color(1.0, 0.85, 0.1)
    return _color(1.0, 0.15, 0.1)


class TwinNode:
    def __init__(self, scene: scene_mod.Scene, *, rate: float, start_s: float, end_s: float | None, loop: bool):
        import rclpy
        from rclpy.node import Node
        from rclpy.qos import DurabilityPolicy, QoSProfile
        from std_msgs.msg import Bool, Float64
        from tf2_ros import TransformBroadcaster
        from visualization_msgs.msg import Marker, MarkerArray
        from nav_msgs.msg import Path as PathMsg
        from sensor_msgs.msg import PointCloud2

        self.scene = scene
        self.rate = rate
        self.loop = loop
        self.start_ns = scene.t0 + int(start_s * 1e9)
        self.end_ns = min(scene.t1, scene.t0 + int(end_s * 1e9)) if end_s else scene.t1
        self.t_ns = self.start_ns
        self.paused = False
        self.node = Node("twin_rviz")
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.pub_world = self.node.create_publisher(Marker, "/twin/world", latched)
        self.pub_truth = self.node.create_publisher(MarkerArray, "/twin/truth", latched)
        self.pub_overview = self.node.create_publisher(MarkerArray, "/twin/overview", latched)
        self.pub_aircraft = self.node.create_publisher(Marker, "/twin/aircraft", 10)
        self.pub_trail = self.node.create_publisher(PathMsg, "/twin/trail", 10)
        self.pub_radar = self.node.create_publisher(PointCloud2, "/twin/radar", 10)
        self.pub_mapper = self.node.create_publisher(PointCloud2, "/twin/mapper_points", 10)
        self.pub_lines = self.node.create_publisher(MarkerArray, "/twin/mapper_lines", 10)
        self.pub_dir = self.node.create_publisher(Marker, "/twin/pl_dir", 10)
        self.pub_caption = self.node.create_publisher(Marker, "/twin/caption", 10)
        self.tf = TransformBroadcaster(self.node)
        self.node.create_subscription(Float64, "/twin/seek", self._seek, 10)
        self.node.create_subscription(Bool, "/twin/pause", lambda m: setattr(self, "paused", bool(m.data)), 10)
        self.Marker, self.MarkerArray, self.PathMsg = Marker, MarkerArray, PathMsg
        self.last_wall = time.monotonic()
        self._stamp = self.node.get_clock().now().to_msg()
        self._static_layers()
        self.node.create_timer(1.0, self._static_layers)  # RViz started later still gets them
        self.node.create_timer(0.04, self._tick)

    # -- helpers --------------------------------------------------------------------

    def _header(self, frame_id: str = FRAME):
        """A new header each time: messages must not share one (rclpy assigns by reference)."""
        from std_msgs.msg import Header
        return Header(frame_id=frame_id, stamp=self._stamp)

    def _seek(self, msg) -> None:
        self.t_ns = int(np.clip(self.scene.t0 + msg.data * 1e9, self.scene.t0, self.scene.t1))

    # -- static layers --------------------------------------------------------------

    def _static_layers(self) -> None:
        s = self.scene
        self._stamp = self.node.get_clock().now().to_msg()
        header = self._header()
        world = self.Marker(header=self._header(), ns="world", id=0, type=self.Marker.MESH_RESOURCE, action=self.Marker.ADD)
        world.mesh_resource = "file://" + str(s.site.visual_mesh)
        world.mesh_use_embedded_materials = True
        world.pose.position = _point(s.site.model_pose[:3])
        q = rotations.matrix_to_quat(rotations.rpy_to_matrix(*s.site.model_pose[3:]))
        world.pose.orientation.w, world.pose.orientation.x, world.pose.orientation.y, world.pose.orientation.z = q
        world.scale.x = world.scale.y = world.scale.z = 1.0
        world.color = _color(0.8, 0.8, 0.8, 1.0)
        self.pub_world.publish(world)

        truth = self.MarkerArray()
        for i, c in enumerate(s.site.conductors):
            m = self.Marker(header=self._header(), ns="conductors", id=i, type=self.Marker.LINE_STRIP, action=self.Marker.ADD)
            m.scale.x = 0.05
            m.color = _color(1.0, 0.9, 0.0)
            m.points = [_point(p) for p in c.points]
            m.pose.orientation.w = 1.0
            truth.markers.append(m)
            label = self.Marker(header=self._header(), ns="conductor_labels", id=i, type=self.Marker.TEXT_VIEW_FACING)
            label.pose.position = _point(c.points[len(c.points) // 2] + [0, 0, 0.3])
            label.pose.orientation.w = 1.0
            label.scale.z = 0.35
            label.color = _color(1.0, 0.9, 0.0)
            label.text = c.id
            truth.markers.append(label)
        for i, p in enumerate(s.site.pylons):
            m = self.Marker(header=self._header(), ns="pylons", id=i, type=self.Marker.CYLINDER, action=self.Marker.ADD)
            m.pose.position = _point([p.base[0], p.base[1], (p.base[2] + p.top_z) / 2])
            m.pose.orientation.w = 1.0
            m.scale.x = m.scale.y = 0.4
            m.scale.z = max(p.top_z - p.base[2], 0.1)
            m.color = _color(0.5, 0.5, 0.6, 0.35)
            truth.markers.append(m)
        self.pub_truth.publish(truth)

        overview = self.MarkerArray()
        if len(s.overview_gz):
            m = self.Marker(header=self._header(), ns="overview_lines", id=0, type=self.Marker.SPHERE_LIST, action=self.Marker.ADD)
            m.scale.x = m.scale.y = m.scale.z = 0.25
            m.color = _color(0.0, 0.9, 1.0)
            m.points = [_point(p) for p in s.overview_gz]
            m.pose.orientation.w = 1.0
            overview.markers.append(m)
        if len(s.pylon_captures_gz):
            m = self.Marker(header=self._header(), ns="pylon_captures", id=0, type=self.Marker.SPHERE_LIST, action=self.Marker.ADD)
            m.scale.x = m.scale.y = m.scale.z = 0.4
            m.color = _color(1.0, 0.0, 1.0)
            m.points = [_point(p) for p in s.pylon_captures_gz]
            m.pose.orientation.w = 1.0
            overview.markers.append(m)
        self.pub_overview.publish(overview)

    # -- per frame ------------------------------------------------------------------

    def _tick(self) -> None:
        now = time.monotonic()
        dt = now - self.last_wall
        self.last_wall = now
        if not self.paused:
            self.t_ns += int(dt * self.rate * 1e9)
        if self.t_ns > self.end_ns:
            if self.loop:
                self.t_ns = self.start_ns
            else:
                self.t_ns = self.end_ns
                self.paused = True
        s = self.scene
        t = self.t_ns
        self._stamp = self.node.get_clock().now().to_msg()
        header = self._header()
        pos, rot = s.traj.at(np.array([t]))
        pos, rot = pos[0], rot[0]
        self._publish_tf(header, pos, rot)
        self._aircraft(header)
        self._trail(header, t)
        lo, hi = np.searchsorted(s.radar_t, [t - RADAR_WINDOW_NS, t])
        self.pub_radar.publish(_cloud(self._header(), s.radar_gz[lo:hi], s.radar_distance[lo:hi]))
        lo, hi = np.searchsorted(s.mapper_t, [t - RADAR_WINDOW_NS, t])
        self.pub_mapper.publish(_cloud(self._header(), s.mapper_gz[lo:hi]))
        live = self._lines(header, t)
        self._direction(header, t, pos)
        self._caption(header, t, pos, live)

    def _publish_tf(self, header, pos, rot) -> None:
        from geometry_msgs.msg import TransformStamped
        q = rotations.matrix_to_quat(rot)
        tf = TransformStamped(header=self._header(), child_frame_id="twin_drone")
        tf.transform.translation.x, tf.transform.translation.y, tf.transform.translation.z = map(float, pos)
        tf.transform.rotation.w, tf.transform.rotation.x, tf.transform.rotation.y, tf.transform.rotation.z = map(float, q)
        out = [tf]
        if self.scene.mount is not None:
            t_m, r_m = self.scene.mount
            qm = rotations.matrix_to_quat(r_m)
            tm = TransformStamped(header=self._header("twin_drone"), child_frame_id="twin_mmwave")
            tm.transform.translation.x, tm.transform.translation.y, tm.transform.translation.z = map(float, t_m)
            tm.transform.rotation.w, tm.transform.rotation.x, tm.transform.rotation.y, tm.transform.rotation.z = map(float, qm)
            out.append(tm)
        self.tf.sendTransform(out)

    def _aircraft(self, header) -> None:
        mesh = self.scene.site.assets / "models/d4s_dc_drone/meshes/tarot650_model_v2_smaller.dae"
        m = self.Marker(header=self._header("twin_drone"), ns="aircraft", id=0, type=self.Marker.MESH_RESOURCE,
                        action=self.Marker.ADD)
        m.mesh_resource = "file://" + str(mesh)
        m.mesh_use_embedded_materials = True
        m.pose.orientation.w = 1.0
        m.scale.x = m.scale.y = m.scale.z = 1.0
        m.color = _color(0.2, 0.4, 1.0, 1.0)
        self.pub_aircraft.publish(m)

    def _trail(self, header, t) -> None:
        from geometry_msgs.msg import PoseStamped
        s = self.scene
        lo, hi = np.searchsorted(s.traj.t_ns, [t - int(TRAIL_SECONDS * 1e9), t])
        idx = np.arange(lo, hi, max(1, (hi - lo) // 600))
        path = self.PathMsg(header=self._header())
        for i in idx:
            p = PoseStamped(header=self._header())
            p.pose.position = _point(s.traj.position[i])
            p.pose.orientation.w = 1.0
            path.poses.append(p)
        self.pub_trail.publish(path)

    def _lines(self, header, t) -> list[tuple[int, str, float]]:
        s = self.scene
        array = self.MarkerArray()
        clear = self.Marker(header=self._header(), ns="mapper_lines", action=self.Marker.DELETEALL)
        array.markers.append(clear)
        live = []
        if len(s.line_t):
            # The newest message at or before t (within 1 s).
            k = np.searchsorted(s.line_t, t, side="right") - 1
            if k >= 0 and t - s.line_t[k] < 1_000_000_000:
                stamp = s.line_t[k]
                sel = np.nonzero(s.line_t == stamp)[0]
                for j, i in enumerate(sel):
                    p, d, err = s.line_gz[i], s.line_dir_gz[i], float(s.line_error[i])
                    m = self.Marker(header=self._header(), ns="mapper_lines", id=2 * j, type=self.Marker.LINE_LIST,
                                    action=self.Marker.ADD)
                    m.scale.x = 0.06
                    m.color = _error_color(err)
                    m.points = [_point(p - 3.0 * d), _point(p + 3.0 * d)]
                    m.pose.orientation.w = 1.0
                    array.markers.append(m)
                    label = self.Marker(header=self._header(), ns="mapper_lines", id=2 * j + 1,
                                        type=self.Marker.TEXT_VIEW_FACING, action=self.Marker.ADD)
                    label.pose.position = _point(p + [0, 0, 0.25])
                    label.pose.orientation.w = 1.0
                    label.scale.z = 0.25
                    label.color = _error_color(err)
                    label.text = f"line {int(s.line_id[i])}: {err:.2f} m ({s.line_conductor[i]})"
                    array.markers.append(label)
                    live.append((int(s.line_id[i]), s.line_conductor[i], err))
        self.pub_lines.publish(array)
        return live

    def _direction(self, header, t, pos) -> None:
        s = self.scene
        m = self.Marker(header=self._header(), ns="pl_dir", id=0, type=self.Marker.ARROW, action=self.Marker.ADD)
        m.scale.x, m.scale.y, m.scale.z = 0.05, 0.12, 0.15
        m.color = _color(1.0, 0.4, 0.0)
        m.pose.orientation.w = 1.0
        if s.pl_dir:
            times = np.array([p[0] for p in s.pl_dir])
            k = np.searchsorted(times, t, side="right") - 1
            if k >= 0 and t - times[k] < 2_000_000_000:
                d = s.pl_dir[k][1]
                m.points = [_point(pos + [0, 0, 0.3]), _point(pos + [0, 0, 0.3] + 1.5 * d)]
                self.pub_dir.publish(m)
                return
        m.action = self.Marker.DELETE
        self.pub_dir.publish(m)

    def _caption(self, header, t, pos, live) -> None:
        s = self.scene
        events = [e for e in s.events if e[0] <= t]
        last = events[-1][1] if events else ""
        near = s.conductors.nearest(pos[None])
        below = -near.vertical[0]
        lines_text = ", ".join(f"{i}:{e:.2f}m" for i, _, e in live[:6]) or "none"
        m = self.Marker(header=self._header(), ns="caption", id=0, type=self.Marker.TEXT_VIEW_FACING, action=self.Marker.ADD)
        m.pose.position = _point(pos + [0, 0, 1.6])
        m.pose.orientation.w = 1.0
        m.scale.z = 0.22
        m.color = _color(1.0, 1.0, 1.0)
        m.text = (f"{s.flight.id}  t={(t - s.t0) / 1e9:6.1f} s  x{self.rate:g}{'  PAUSED' if self.paused else ''}\n"
                  f"{last}\n"
                  f"nearest {s.conductors.ids[int(near.conductor[0])]}: {near.distance[0]:.2f} m "
                  f"({'below' if below > 0 else 'above'} {abs(below):.2f} m, lateral {near.lateral[0]:+.2f} m)\n"
                  f"mapper lines: {lines_text}\n"
                  f"datum {s.calibration['vertical_offset_m']:+.2f} m, shift {s.calibration['horizontal_offset_gazebo_xy_m'][0]:+.2f}/"
                  f"{s.calibration['horizontal_offset_gazebo_xy_m'][1]:+.2f} m, radar mount {s.calibration['radar_mount']}")
        self.pub_caption.publish(m)


def run(args) -> int:
    import rclpy

    scene = scene_mod.load(args.flight, standing_height_m=args.standing_height, vertical_offset_m=args.vertical_offset,
                           horizontal_offset_m=tuple(args.horizontal_offset) if args.horizontal_offset else None,
                           radar_mount=args.radar_mount,
                           overviews=Path(args.overviews) if args.overviews else None)
    print(f"twin rviz: {scene.flight.id}, {(scene.t1 - scene.t0) / 1e9:.0f} s, {len(scene.radar_gz)} radar returns, "
          f"{len(scene.line_t)} mapper lines; calibration {scene.calibration}", flush=True)
    rviz = None
    if not args.no_rviz and shutil.which("rviz2"):
        config = Path(__file__).resolve().parents[1] / "rviz" / "twin.rviz"
        rviz = subprocess.Popen(["rviz2", "-d", str(config)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
    def interrupt(signum, frame):  # a kill ends RViz too (it runs in its own session)
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    rclpy.init()
    node = TwinNode(scene, rate=args.rate, start_s=args.start, end_s=args.end, loop=args.loop)
    try:
        while rclpy.ok():
            rclpy.spin_once(node.node, timeout_sec=0.05)
            if rviz is not None and rviz.poll() is not None:
                break
    except KeyboardInterrupt:
        pass
    finally:
        if rviz is not None and rviz.poll() is None:
            os.killpg(rviz.pid, signal.SIGTERM)
        node.node.destroy_node()
        rclpy.try_shutdown()
    return 0
