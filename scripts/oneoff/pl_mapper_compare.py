#!/usr/bin/env python3
"""ONE-OFF (not maintained): helpers of pl_mapper_compare.sh, the 2026-12-09 side-by-side replay of the
PL mapper's duplicate-line fix (Core d11c718) against the field output. Not part of the CLI.

Run in the devcontainer with ROS and the workspace install sourced:

``analyze <bag> [<bag> ...]``
    Reads ``iii_drone_interfaces/Powerline`` messages from bags and reports,
    over a time window, the share of messages (published at a fixed 40 Hz, so
    the share of time) in which two visible lines are closer than
    ``--threshold`` (1 m) to each other, measured perpendicular to the
    power-line direction, and the mean number of visible lines. ``--bin``
    prints the same per time bin, to find the interesting part of a flight.

``overlay``
    A ROS node for the replay comparison: it subscribes to the original
    (``/original/perception/pl_mapper/powerline``) and the replayed
    (``/perception/pl_mapper/powerline``) estimates and publishes a
    ``MarkerArray`` on ``/pl_mapper_compare/markers``: every visible line as a
    cable segment along the power-line direction (original red, new green), a
    legend, and the running line counts and duplicate share of each side. It
    also republishes the replayed ``points_est`` on
    ``/pl_mapper_compare/new_points_est`` stamped with the bag clock: the
    mapper stamps its output with wall time, which RViz cannot place in a
    ``world`` fixed frame.

``lifecycle <node> configure activate [--optional]``
    Takes a lifecycle node through its transitions without a ros2cli daemon.

``static-tf <bag>``
    Publishes the bag's recorded ``/tf_static`` latched (a player started at
    an offset skips the static transforms recorded at the bag's start).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

DEFAULT_TOPIC = "/perception/pl_mapper/powerline"
ORIGINAL_TOPIC = "/original/perception/pl_mapper/powerline"
DEFAULT_THRESHOLD_M = 1.0


# ------------------------------------------------------------------ metric


def _perpendicular_distance(a, b, normal) -> float:
    dx, dy, dz = a[0] - b[0], a[1] - b[1], a[2] - b[2]
    nx, ny, nz = normal
    norm = math.sqrt(nx * nx + ny * ny + nz * nz)
    if norm > 1e-9:
        nx, ny, nz = nx / norm, ny / norm, nz / norm
        along = dx * nx + dy * ny + dz * nz
        dx, dy, dz = dx - along * nx, dy - along * ny, dz - along * nz
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def line_positions(msg) -> list[tuple[float, float, float]]:
    return [(line.pose.position.x, line.pose.position.y, line.pose.position.z) for line in msg.lines]


def plane_normal(msg) -> tuple[float, float, float]:
    n = msg.projection_plane.normal
    return (n.x, n.y, n.z)


def min_pair_distance(msg) -> float:
    """The smallest distance between two visible lines, perpendicular to the lines; inf below two lines."""
    positions = line_positions(msg)
    normal = plane_normal(msg)
    best = math.inf
    for i in range(len(positions)):
        for j in range(i + 1, len(positions)):
            best = min(best, _perpendicular_distance(positions[i], positions[j], normal))
    return best


NEAR_DRONE_M = 1.0


def nearest_line_to_drone(msg) -> float:
    """The distance of the nearest visible line from the drone (the lines are in the drone frame); inf without lines."""
    return min((math.sqrt(x * x + y * y + z * z) for x, y, z in line_positions(msg)), default=math.inf)


@dataclass
class Tally:
    messages: int = 0
    duplicates: int = 0
    lines: int = 0
    two_or_more: int = 0
    near_drone: int = 0
    held: int = 0

    def add(self, msg, threshold: float) -> bool:
        self.messages += 1
        self.lines += len(msg.lines)
        self.two_or_more += len(msg.lines) >= 2
        duplicate = min_pair_distance(msg) < threshold
        self.duplicates += duplicate
        self.near_drone += nearest_line_to_drone(msg) < NEAR_DRONE_M
        # Powerline.estimate 2-4: lines the mapper holds (0 in recordings
        # before the field existed).
        self.held += int(getattr(msg, "estimate", 0)) in (2, 3, 4)
        return duplicate

    def as_dict(self) -> dict:
        n = max(self.messages, 1)
        return {
            "messages": self.messages,
            "duplicate_share": self.duplicates / n,
            "mean_visible_lines": self.lines / n,
            "two_or_more_share": self.two_or_more / n,
            # Of the messages with two or more lines (the review's measure).
            "duplicate_share_of_multi_line": self.duplicates / max(self.two_or_more, 1),
            "line_near_drone_share": self.near_drone / n,
            "held_share": self.held / n,
        }


# ----------------------------------------------------------------- analyze


@dataclass
class Window:
    start: float | None = None
    end: float | None = None

    def contains(self, t: float) -> bool:
        return (self.start is None or t >= self.start) and (self.end is None or t < self.end)


@dataclass
class Analysis:
    total: Tally = field(default_factory=Tally)
    bins: dict[int, Tally] = field(default_factory=dict)


def _bag_start_s(bag: str) -> float:
    import yaml

    metadata = yaml.safe_load((Path(bag) / "metadata.yaml").read_text())
    info = metadata["rosbag2_bagfile_information"]
    return info["starting_time"]["nanoseconds_since_epoch"] * 1e-9


def read_messages(bag: str, topic: str) -> Iterable[tuple[float, object]]:
    import rosbag2_py
    from rclpy.serialization import deserialize_message
    from rosidl_runtime_py.utilities import get_message

    reader = rosbag2_py.SequentialReader()
    reader.open(rosbag2_py.StorageOptions(uri=bag), rosbag2_py.ConverterOptions("", ""))
    types = {t.name: t.type for t in reader.get_all_topics_and_types()}
    if topic not in types:
        return
    reader.set_filter(rosbag2_py.StorageFilter(topics=[topic]))
    message_type = get_message(types[topic])
    while reader.has_next():
        _, data, stamp_ns = reader.read_next()
        try:
            msg = deserialize_message(data, message_type)
        except Exception:
            # Recorded before Powerline gained trailing fields (estimate,
            # last_measurement_stamp): read with them zero.
            msg = deserialize_message(bytes(data) + bytes(16), message_type)
        yield stamp_ns * 1e-9, msg


def analyze(bags: Sequence[str], topic: str, window: Window, origin: float | None,
            threshold: float, bin_s: float | None) -> Analysis:
    result = Analysis()
    for bag in bags:
        t0 = origin if origin is not None else _bag_start_s(bag)
        for stamp, msg in read_messages(bag, topic):
            t = stamp - t0
            if not window.contains(t):
                continue
            result.total.add(msg, threshold)
            if bin_s:
                result.bins.setdefault(int(t // bin_s), Tally()).add(msg, threshold)
    return result


def analyze_main(args: argparse.Namespace) -> int:
    window = Window(args.start, args.end)
    result = analyze(args.bags, args.topic, window, args.origin, args.threshold, args.bin)
    summary = {"topic": args.topic, "bags": args.bags, "start": args.start, "end": args.end,
               "threshold_m": args.threshold, **result.total.as_dict()}
    if args.json:
        if args.bin:
            summary["bins"] = {str(k * args.bin): v.as_dict() for k, v in sorted(result.bins.items())}
        print(json.dumps(summary))
        return 0
    if args.bin:
        print(f"{'t [s]':>8} {'msgs':>6} {'dup %':>6} {'lines':>6}")
        for key, tally in sorted(result.bins.items()):
            d = tally.as_dict()
            print(f"{key * args.bin:8.0f} {d['messages']:6d} {100 * d['duplicate_share']:6.1f} "
                  f"{d['mean_visible_lines']:6.2f}")
    d = result.total.as_dict()
    print(f"{args.topic}: {d['messages']} messages, two visible lines closer than {args.threshold:g} m "
          f"in {100 * d['duplicate_share']:.1f} % ({100 * d['duplicate_share_of_multi_line']:.1f} % of those "
          f"with two or more lines), mean visible lines {d['mean_visible_lines']:.2f}, a line within "
          f"{NEAR_DRONE_M:g} m of the drone in {100 * d['line_near_drone_share']:.1f} %, "
          f"held (not measured) {100 * d['held_share']:.1f} %")
    return 0


# ----------------------------------------------------------------- overlay


OVERLAY_SIDES = (
    # topic, label, rgb, namespace
    (ORIGINAL_TOPIC, "ORIGINAL (field, recorded)", (1.0, 0.15, 0.15), "original"),
    (DEFAULT_TOPIC, "NEW (current code, replayed)", (0.15, 1.0, 0.25), "new"),
)


def overlay_main(args: argparse.Namespace) -> int:
    import rclpy
    from geometry_msgs.msg import Point
    from iii_drone_interfaces.msg import Powerline
    from rclpy.executors import ExternalShutdownException
    from rclpy.node import Node
    from rclpy.qos import QoSProfile, ReliabilityPolicy
    from sensor_msgs.msg import PointCloud2
    from visualization_msgs.msg import Marker, MarkerArray

    class Overlay(Node):
        def __init__(self) -> None:
            super().__init__("pl_mapper_compare_overlay")
            self.frame = args.frame
            self.half_length = args.segment_length / 2.0
            self.latest: dict[str, object] = {}
            self.tallies = {ns: Tally() for _, _, _, ns in OVERLAY_SIDES}
            self.publisher = self.create_publisher(MarkerArray, "/pl_mapper_compare/markers", 10)
            qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)
            for topic, _, _, ns in OVERLAY_SIDES:
                self.create_subscription(Powerline, topic, lambda msg, ns=ns: self._on(ns, msg), qos)
            self.create_timer(0.1, self._publish)
            self.points_pub = self.create_publisher(PointCloud2, "/pl_mapper_compare/new_points_est", 10)
            self.create_subscription(PointCloud2, "/perception/pl_mapper/points_est", self._restamp, qos)
            # The mapper's START (with reset) commands these two nodes, which a
            # replay does not run: stand-ins that acknowledge, so a reset works.
            from iii_drone_interfaces.srv import SystemCommand

            for name in ("/perception/hough_transformer/command", "/perception/pl_dir_computer/command"):
                self.create_service(SystemCommand, name, lambda request, response: response)

        def _restamp(self, msg) -> None:
            msg.header.stamp = self.get_clock().now().to_msg()
            self.points_pub.publish(msg)

        def _on(self, ns: str, msg) -> None:
            self.latest[ns] = msg
            self.tallies[ns].add(msg, args.threshold)

        def _text(self, marker_id: int, z: float, text: str, rgb) -> Marker:
            m = Marker()
            m.header.frame_id = self.frame
            m.ns, m.id, m.type, m.action = "legend", marker_id, Marker.TEXT_VIEW_FACING, Marker.ADD
            m.pose.position.x, m.pose.position.y, m.pose.position.z = 0.0, 0.0, z
            m.pose.orientation.w = 1.0
            m.scale.z = 0.35
            m.color.r, m.color.g, m.color.b, m.color.a = (*rgb, 1.0)
            m.text = text
            return m

        def _lines(self, ns: str, rgb, msg) -> Marker:
            m = Marker()
            m.header.frame_id = self.frame
            m.ns, m.id, m.type, m.action = ns, 0, Marker.LINE_LIST, Marker.ADD
            m.pose.orientation.w = 1.0
            m.scale.x = 0.06 if ns == "new" else 0.12
            m.color.r, m.color.g, m.color.b, m.color.a = (*rgb, 1.0 if ns == "new" else 0.55)
            if msg is not None:
                nx, ny, nz = plane_normal(msg)
                norm = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
                nx, ny, nz = nx / norm, ny / norm, nz / norm
                h = self.half_length
                for x, y, z in line_positions(msg):
                    m.points.append(Point(x=x - h * nx, y=y - h * ny, z=z - h * nz))
                    m.points.append(Point(x=x + h * nx, y=y + h * ny, z=z + h * nz))
            return m

        def _publish(self) -> None:
            array = MarkerArray()
            z = args.legend_height
            for index, (_, label, rgb, ns) in enumerate(OVERLAY_SIDES):
                msg = self.latest.get(ns)
                array.markers.append(self._lines(ns, rgb, msg))
                now_lines = len(msg.lines) if msg is not None else 0
                gap = min_pair_distance(msg) if msg is not None else math.inf
                d = self.tallies[ns].as_dict()
                gap_text = f"{gap:.2f} m" if math.isfinite(gap) else "-"
                text = (f"{label}: {now_lines} lines now, closest pair {gap_text} | "
                        f"pair < {args.threshold:g} m {100 * d['duplicate_share']:.0f} % of the time, "
                        f"mean {d['mean_visible_lines']:.1f} lines")
                array.markers.append(self._text(index, z - 0.5 * index, text, rgb))
            self.publisher.publish(array)

    rclpy.init()
    node = Overlay()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        for _, label, _, ns in OVERLAY_SIDES:
            d = node.tallies[ns].as_dict()
            print(f"{label}: {d['messages']} messages, pair < {args.threshold:g} m in "
                  f"{100 * d['duplicate_share']:.1f} %, mean visible lines {d['mean_visible_lines']:.2f}",
                  flush=True)
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    return 0


# ----------------------------------------------------------------- static TF


def static_tf_main(args: argparse.Namespace) -> int:
    """Latch the bag's recorded /tf_static: a player started at an offset skips it."""
    import rclpy
    from rclpy.executors import ExternalShutdownException
    from rclpy.node import Node
    from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
    from tf2_msgs.msg import TFMessage

    transforms = {}
    for _, msg in read_messages(args.bag, "/tf_static"):
        for transform in msg.transforms:
            transforms[(transform.header.frame_id, transform.child_frame_id)] = transform
    if not transforms:
        print(f"{args.bag} holds no /tf_static", file=sys.stderr)
        return 2
    rclpy.init()
    node = Node("pl_mapper_compare_static_tf")
    qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE, durability=DurabilityPolicy.TRANSIENT_LOCAL)
    publisher = node.create_publisher(TFMessage, "/tf_static", qos)
    publisher.publish(TFMessage(transforms=list(transforms.values())))
    for (parent, child), t in sorted(transforms.items()):
        r, p = t.transform.rotation, t.transform.translation
        print(f"recorded /tf_static {parent} -> {child}: xyz ({p.x:.3f}, {p.y:.3f}, {p.z:.3f}), "
              f"xyzw ({r.x:.4f}, {r.y:.4f}, {r.z:.4f}, {r.w:.4f})", flush=True)
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    return 0


# ---------------------------------------------------------------- lifecycle


def lifecycle_main(args: argparse.Namespace) -> int:
    """Take a lifecycle node through transitions (no ros2cli daemon is spawned)."""
    import time

    import rclpy
    from lifecycle_msgs.msg import Transition
    from lifecycle_msgs.srv import ChangeState
    from rclpy.node import Node

    ids = {"configure": Transition.TRANSITION_CONFIGURE, "activate": Transition.TRANSITION_ACTIVATE}
    rclpy.init()
    node = Node("pl_mapper_compare_lifecycle")
    try:
        client = node.create_client(ChangeState, f"{args.node}/change_state")
        deadline = time.monotonic() + args.timeout
        if not client.wait_for_service(timeout_sec=args.timeout):
            if args.optional:
                print(f"{args.node}: not a lifecycle node (no change_state service); nothing to do", flush=True)
                return 0
            print(f"{args.node}: no change_state service within {args.timeout:g} s", file=sys.stderr)
            return 3
        for name in args.transitions:
            request = ChangeState.Request()
            request.transition.id = ids[name]
            future = client.call_async(request)
            rclpy.spin_until_future_complete(node, future, timeout_sec=max(1.0, deadline - time.monotonic()))
            if not future.done() or not future.result().success:
                print(f"{args.node}: {name} failed", file=sys.stderr)
                return 4
            print(f"{args.node}: {name} done", flush=True)
        return 0
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


# -------------------------------------------------------------------- main


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="mode", required=True)

    a = sub.add_parser("analyze", help="duplicate-line share of Powerline messages in bags")
    a.add_argument("bags", nargs="+", help="bag folders (with metadata.yaml)")
    a.add_argument("--topic", default=DEFAULT_TOPIC)
    a.add_argument("--start", type=float, default=None, help="window start, s after --origin")
    a.add_argument("--end", type=float, default=None, help="window end, s after --origin")
    a.add_argument("--origin", type=float, default=None,
                   help="time zero as UNIX seconds (default: each bag's own start)")
    a.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD_M)
    a.add_argument("--bin", type=float, default=None, help="also report per bin of this many seconds")
    a.add_argument("--json", action="store_true")
    a.set_defaults(func=analyze_main)

    o = sub.add_parser("overlay", help="RViz markers comparing the original and the replayed estimate")
    o.add_argument("--frame", default="drone")
    o.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD_M)
    o.add_argument("--segment-length", type=float, default=8.0, help="drawn length of each line, m")
    o.add_argument("--legend-height", type=float, default=-1.5, help="legend height in the drone frame, m")
    o.set_defaults(func=overlay_main)

    s = sub.add_parser("static-tf", help="publish a bag's recorded /tf_static, latched")
    s.add_argument("bag")
    s.set_defaults(func=static_tf_main)

    lc = sub.add_parser("lifecycle", help="take a lifecycle node through transitions")
    lc.add_argument("node", help="fully qualified node name")
    lc.add_argument("transitions", nargs="+", choices=("configure", "activate"))
    lc.add_argument("--timeout", type=float, default=60.0)
    lc.add_argument("--optional", action="store_true",
                    help="succeed when the node has no lifecycle (the configuration server is always on)")
    lc.set_defaults(func=lifecycle_main)

    args, _ = parser.parse_known_args(argv)  # tolerate --ros-args
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
