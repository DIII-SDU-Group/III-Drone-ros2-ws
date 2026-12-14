"""Waits on the vehicle's progress run in the vehicle's time (vehicle_time.py):
simulation time from /clock in a SIM or HIL runtime, monotonic otherwise."""

from types import SimpleNamespace

import pytest

from iii_drone_mcp import agent_tools
from iii_drone_mcp.agent_tools import DroneAgentTools, ToolResult
from iii_drone_mcp.mission_deploy_workflow import MissionDeployWorkflow, build_parser
from iii_drone_mcp.vehicle_time import VehicleDeadline, WALL_CAP_FACTOR


class Clocks:
    """A wall clock and a simulation clock at rate x real time."""

    def __init__(self, rate=0.3, sim=100.0):
        self.wall = 1000.0
        self.rate = rate
        self.sim = sim
        self.live = True

    def advance(self, wall_s):
        self.wall += wall_s
        self.sim += wall_s * self.rate

    def wall_now(self):
        return self.wall

    def sim_now(self):
        return self.sim if self.live else None


def test_without_simulation_time_the_deadline_is_the_monotonic_clock():
    clocks = Clocks()
    deadline = VehicleDeadline(5.0, None, wall_now=clocks.wall_now)
    assert not deadline.simulated
    clocks.advance(4.9)
    assert not deadline.expired() and deadline.remaining() == pytest.approx(0.1)
    clocks.advance(0.2)
    assert deadline.expired()


def test_a_stale_clock_at_the_start_means_wall_time():
    clocks = Clocks()
    clocks.live = False
    deadline = VehicleDeadline(5.0, clocks.sim_now, wall_now=clocks.wall_now)
    assert not deadline.simulated


def test_in_simulation_time_a_slow_simulation_stretches_the_wait():
    clocks = Clocks(rate=0.3)
    deadline = VehicleDeadline(5.0, clocks.sim_now, wall_now=clocks.wall_now)
    assert deadline.simulated
    clocks.advance(10.0)  # 3 s simulated
    assert not deadline.expired() and deadline.remaining() == pytest.approx(2.0)
    clocks.advance(7.0)  # 5.1 s simulated
    assert deadline.expired()


def test_a_stopped_simulation_ends_the_wait_after_its_wall_cap():
    clocks = Clocks(rate=0.0)
    deadline = VehicleDeadline(5.0, clocks.sim_now, wall_now=clocks.wall_now)
    clocks.advance(5.0 * WALL_CAP_FACTOR - 1.0)
    assert not deadline.expired()
    clocks.advance(2.0)
    assert deadline.expired()


def test_a_clock_that_goes_stale_keeps_its_last_time_until_the_cap():
    clocks = Clocks(rate=1.0)
    deadline = VehicleDeadline(5.0, clocks.sim_now, wall_now=clocks.wall_now)
    clocks.advance(2.0)
    assert deadline.elapsed() == pytest.approx(2.0)
    clocks.live = False
    clocks.advance(10.0)
    assert deadline.elapsed() == pytest.approx(2.0) and not deadline.expired()


def _tools(simulated, monkeypatch):
    tools = object.__new__(DroneAgentTools)
    tools._profile_evidence = lambda: SimpleNamespace(simulated=simulated)
    tools.node = SimpleNamespace(get_logger=lambda: SimpleNamespace(warn=lambda *_: None))
    created = []

    class FakeSimClock:
        def __init__(self):
            created.append(self)

        def wait_live(self, _timeout):
            return True

        def now(self):
            return 42.0

        def close(self):
            pass

    monkeypatch.setattr(agent_tools, "SimClock", FakeSimClock)
    return tools, created


def test_a_real_aircraft_never_reads_clock(monkeypatch):
    tools, created = _tools(False, monkeypatch)
    deadline = tools._vehicle_deadline(3.0)
    assert not deadline.simulated and created == []


def test_a_sim_or_hil_runtime_reads_clock(monkeypatch):
    tools, created = _tools(True, monkeypatch)
    deadline = tools._vehicle_deadline(3.0)
    assert deadline.simulated and len(created) == 1
    tools._vehicle_deadline(3.0)
    assert len(created) == 1  # one reader


def test_the_takeoff_mode_exit_waits_in_simulation_time(tmp_path, monkeypatch):
    """At 0.3 x real time PX4 leaves its takeoff mode after 12 s of wall time
    (3.6 s simulated): a 5 s timeout must not expire on the wall clock."""
    args = build_parser().parse_args(
        ["--artifact-dir", str(tmp_path), "--status-path", str(tmp_path / "status.json"),
         "--takeoff-mode-exit-timeout-sec", "5"])
    args.pid = 1
    workflow = MissionDeployWorkflow(args)
    clocks = Clocks(rate=0.3)
    monkeypatch.setattr("iii_drone_mcp.mission_deploy_workflow.time.sleep", clocks.advance)
    from px4_msgs.msg import VehicleLandDetected, VehicleStatus

    def take_message(topic, _type, _timeout, required=False):
        clocks.advance(0.1)
        if topic == "/fmu/out/vehicle_status_v1":
            status = VehicleStatus()
            status.arming_state = VehicleStatus.ARMING_STATE_ARMED
            status.nav_state = (VehicleStatus.NAVIGATION_STATE_AUTO_LOITER if clocks.wall >= 1012.0
                                else VehicleStatus.NAVIGATION_STATE_AUTO_TAKEOFF)
            return status
        land = VehicleLandDetected()
        land.landed = False
        return land

    tools = SimpleNamespace(
        _take_message=take_message,
        _vehicle_deadline=lambda timeout: VehicleDeadline(timeout, clocks.sim_now, wall_now=clocks.wall_now))
    result = workflow._wait_takeoff_mode_exit(tools)
    assert result.success, result.message
    assert clocks.wall >= 1012.0 and clocks.sim - 100.0 < 5.0
    # On the wall clock (a real aircraft) the same wait would have expired.
    clocks = Clocks(rate=0.3)
    tools._vehicle_deadline = lambda timeout: VehicleDeadline(timeout, None, wall_now=clocks.wall_now)
    monkeypatch.setattr("iii_drone_mcp.mission_deploy_workflow.time.sleep", clocks.advance)
    assert not workflow._wait_takeoff_mode_exit(tools).success
