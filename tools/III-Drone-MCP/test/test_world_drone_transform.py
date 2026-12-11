"""The world->drone lookup keeps one TF listener (W7 final4, 2026-12-11).

A listener made per lookup kept its /tf and /tf_static subscriptions for the process's life;
a workflow's pose waits made thousands until a new one no longer received a transform within
its timeout.
"""
import threading
import time

import pytest

rclpy = pytest.importorskip("rclpy")
from geometry_msgs.msg import TransformStamped  # noqa: E402
from tf2_ros import TransformBroadcaster  # noqa: E402

from iii_drone_mcp.agent_tools import DroneAgentTools  # noqa: E402


@pytest.fixture
def ros():
    context = rclpy.context.Context()
    rclpy.init(context=context, domain_id=187)
    tools_node = rclpy.create_node("world_drone_lookup_tools", context=context)
    publisher_node = rclpy.create_node("world_drone_lookup_publisher", context=context)
    tool = DroneAgentTools.__new__(DroneAgentTools)
    tool.node = tools_node
    yield tool, publisher_node, context
    tools_node.destroy_node()
    publisher_node.destroy_node()
    rclpy.shutdown(context=context)


def _publish_for(node, seconds, stamp_sec, x):
    broadcaster = TransformBroadcaster(node)

    def run():
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            message = TransformStamped()
            message.header.frame_id = "world"
            message.header.stamp.sec = stamp_sec
            message.child_frame_id = "drone"
            message.transform.translation.x = x
            message.transform.rotation.w = 1.0
            broadcaster.sendTransform(message)
            time.sleep(0.02)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def _tf_subscriptions(node):
    return sum(1 for subscription in node.subscriptions if subscription.topic_name in ("/tf", "/tf_static"))


def test_lookups_share_one_listener_and_never_return_an_earlier_sessions_pose(ros, monkeypatch):
    tool, publisher, context = ros
    monkeypatch.setattr(rclpy, "ok", lambda: context.ok())
    sim_time = {"now": 100.0}
    tool._sim_clock_now = lambda: (lambda: sim_time["now"])
    monkeypatch.setattr(rclpy, "spin_once", lambda node, timeout_sec=None: _spin(node, context, timeout_sec))

    thread = _publish_for(publisher, 2.0, 100, 1.0)
    for _ in range(5):
        transform = tool._lookup_world_drone_transform(timeout_sec=2.0)
        assert transform["pose"]["x"] == pytest.approx(1.0)
    thread.join()
    assert _tf_subscriptions(tool.node) == 2  # /tf and /tf_static, once

    # A SIM restart: sim time starts lower, and transforms of the earlier session are
    # still queued. The new session's pose, not the old one's.
    old = _publish_for(publisher, 0.3, 100, 1.0)
    old.join()
    sim_time["now"] = 5.0
    thread = _publish_for(publisher, 2.0, 5, 2.0)
    transform = tool._lookup_world_drone_transform(timeout_sec=2.0)
    thread.join()
    assert transform["pose"]["x"] == pytest.approx(2.0)
    assert transform["stamp"]["sec"] == 5
    assert _tf_subscriptions(tool.node) == 2


_executors = {}


def _spin(node, context, timeout_sec):
    executor = _executors.get(id(node))
    if executor is None:
        executor = rclpy.executors.SingleThreadedExecutor(context=context)
        executor.add_node(node)
        _executors[id(node)] = executor
    executor.spin_once(timeout_sec=timeout_sec)
