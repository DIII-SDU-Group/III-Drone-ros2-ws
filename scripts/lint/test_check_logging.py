"""Tests of the logging lint (scripts/lint/check_logging.py): each rule on small sources."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_logging as cl  # noqa: E402


def _cpp(source: str) -> list[str]:
    return [f.rule for f in cl.check_cpp(Path("x.cpp"), source, set(cl.ALL_RULES))]


def _py(source: str, *, silent=True, prints=True) -> list[tuple[str, int]]:
    return [(f.rule, f.line) for f in cl.check_python(
        Path("x.py"), source, set(cl.ALL_RULES), silent_scope=silent, print_scope=prints)]


def test_an_unthrottled_log_in_a_named_callback_is_reported():
    source = """
void Node::odometryCallback(const Msg & msg) {
    RCLCPP_WARN(get_logger(), "no transform: %s", e.what());
}
"""
    assert _cpp(source) == ["cpp-callback"]


def test_throttled_once_and_marked_logs_pass():
    source = """
void Node::odometryCallback(const Msg & msg) {
    RCLCPP_WARN_THROTTLE(get_logger(), *get_clock(), 2000, "no transform: %s", e.what());
    RCLCPP_INFO_ONCE(get_logger(), "first message");
    RCLCPP_WARN(  // log: edge tf_missing_
        get_logger(), "lost");
}
"""
    assert _cpp(source) == []


def test_a_marker_on_the_header_covers_the_whole_callback():
    source = """
// log: per-request (a service)
void Node::commandCallback(const Req req, Res res) {
    RCLCPP_INFO(get_logger(), "starting");
    RCLCPP_WARN(get_logger(), "unknown command %d", req->command);
}
"""
    assert _cpp(source) == []


def test_lambdas_and_bound_methods_of_registrations_are_callbacks():
    source = """
void Node::configure() {
    sub_ = create_subscription<Msg>("t", 10, [this](const Msg::SharedPtr msg) {
        RCLCPP_INFO(get_logger(), "got %d", msg->data);
    });
    timer_ = create_wall_timer(100ms, std::bind(&Node::poll, this));
    RCLCPP_INFO(get_logger(), "configured");
}
void Node::poll() {
    RCLCPP_ERROR(get_logger(), "poll failed: %s", why.c_str());
}
"""
    assert _cpp(source) == ["cpp-callback", "cpp-callback"]


def test_strings_and_comments_do_not_confuse_the_scanner():
    source = """
void Node::statusTimer() {
    // RCLCPP_WARN(get_logger(), "commented out");
    const char * text = "RCLCPP_WARN( in a string {";
    const int big = 1'000'000;
}
"""
    assert _cpp(source) == []


def test_python_timer_callbacks_need_a_throttle_or_a_marker():
    source = """
class Node:
    def __init__(self):
        self.create_timer(0.1, self._tick)
        self.create_subscription(Msg, "t", self._on_msg, 10)

    def _tick(self):
        self.get_logger().warn("late")
        self.get_logger().warn("late", throttle_duration_sec=2.0)
        self.get_logger().info("changed")  # log: edge changed_

    def _on_msg(self, msg):
        self.get_logger().error("bad frame")
"""
    assert _py(source) == [("py-callback", 8), ("py-callback", 13)]


def test_swallowed_exceptions_log_hand_back_or_say_why():
    source = """
def a():
    try:
        x()
    except Exception:
        pass

def b():
    try:
        x()
    except OSError:  # silent: absent is fine
        return None

def c():
    try:
        x()
    except Exception as exc:
        return {"error": str(exc)}

def d():
    try:
        x()
    except Exception as exc:
        LOGGER.warning("x failed: %s", exc)
        return None
"""
    assert _py(source) == [("py-silent", 5)]
    assert _py(source, silent=False) == []


def test_prints_belong_to_main_or_carry_the_cli_marker():
    source = """
def run():
    print("hello")
    print("STATUS {}")  # log: cli

def main():
    print("usage")

if __name__ == "__main__":
    print("x")
"""
    assert _py(source) == [("py-print", 3)]
    assert _py(source, prints=False) == []


def test_bare_failure_messages_are_reported():
    assert _cpp('void f() {\n    RCLCPP_ERROR(get_logger(), "Configuration failed.");\n}\n') == ["bare-message"]
    assert _cpp('void f() {\n    RCLCPP_ERROR(get_logger(), "configure failed: %s", why);\n}\n') == []
    assert _py('def f():\n    LOGGER.error("Process is not running.")\n') == [("bare-message", 2)]


def test_a_method_a_tick_calls_is_a_callback_too():
    """A BT condition's onTick() called evaluate(), which logged at INFO on
    every tick (9 lines/s while Leave Cable re-confirmed the latch)."""
    source = """
BT::NodeStatus Verify::onTick(const Msg & msg) {
    return evaluate(now());
}
BT::NodeStatus Verify::evaluate(const rclcpp::Time & now) {
    RCLCPP_INFO(logger, "latched");
    return check(now);
}
bool Verify::check(const rclcpp::Time & now) {
    RCLCPP_WARN(logger, "two calls deep: not followed");
    RCLCPP_INFO(logger, "on change");  // log: edge last_
    return true;
}
void Verify::configure() {
    RCLCPP_INFO(logger, "once at configure");
}
"""
    findings = cl.check_cpp(Path("x.cpp"), source, {"cpp-callback"})
    assert [finding.line for finding in findings] == [6]
