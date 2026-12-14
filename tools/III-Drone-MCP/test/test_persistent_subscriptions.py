"""The tools' reads keep their subscriptions: no graph change per read (W7 10.3, 2026-12-10).

A subscription made and destroyed per read changes the ROS graph twice, and each change makes
every graph watcher (the flight recorder above all) re-scan the graph.
"""
from types import SimpleNamespace

import pytest
from rclpy.qos import DurabilityPolicy, QoSProfile, qos_profile_sensor_data

from iii_drone_mcp import agent_tools
from iii_drone_mcp.agent_tools import DroneAgentTools


class FakeNode:
    def __init__(self):
        self.created, self.destroyed, self.callbacks = [], [], {}

    def create_subscription(self, message_type, topic, callback, qos):
        self.created.append(topic)
        self.callbacks.setdefault(topic, []).append(callback)
        return SimpleNamespace(topic=topic)

    def destroy_subscription(self, subscription):
        self.destroyed.append(subscription.topic)


@pytest.fixture
def tools(monkeypatch):
    tool = DroneAgentTools.__new__(DroneAgentTools)
    tool.node = FakeNode()
    tool._persistent_subscriptions = {}
    published = []

    def spin_once(node, timeout_sec=None):
        if published:
            message = published.pop(0)
            for topic, callbacks in node.callbacks.items():
                if topic == message[0]:
                    for callback in callbacks:
                        callback(message[1])

    monkeypatch.setattr(agent_tools.rclpy, "spin_once", spin_once)
    monkeypatch.setattr(agent_tools.rclpy, "ok", lambda: True)
    tool.publish = lambda topic, message: published.append((topic, message))
    return tool


def test_reads_keep_one_subscription_per_topic_and_qos(tools):
    for value in (1, 2, 3):
        tools.publish("/a", value)
        assert tools._take_message("/a", int, 1.0) == value
    assert tools.node.created == ["/a"] and tools.node.destroyed == []


def test_a_read_waits_for_a_message_after_it_started(tools):
    tools.publish("/a", 1)
    assert tools._take_message("/a", int, 1.0) == 1
    # Nothing new: a volatile read times out instead of returning the old message.
    assert tools._take_message("/a", int, 0.2, required=False) is None
    with pytest.raises(TimeoutError):
        tools._take_message("/a", int, 0.1)


def test_a_latched_topic_answers_with_its_last_message_at_once(tools):
    latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
    tools.publish("/l", "x")
    assert tools._take_message("/l", str, 1.0, qos_profile=latched) == "x"
    assert tools._take_message("/l", str, 0.0, qos_profile=latched) == "x"
    # A different QoS is a different subscription (the same topic, volatile).
    tools.publish("/l", "y")
    assert tools._take_message("/l", str, 1.0, qos_profile=qos_profile_sensor_data) == "y"
    assert tools.node.created == ["/l", "/l"]
