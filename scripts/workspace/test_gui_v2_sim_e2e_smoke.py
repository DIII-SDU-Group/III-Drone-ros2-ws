from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
import json
from contextlib import nullcontext
import threading

import pytest


SCRIPT = Path(__file__).with_name("gui_v2_sim_e2e_smoke.py")
SPEC = spec_from_file_location("gui_v2_sim_e2e_smoke", SCRIPT)
assert SPEC and SPEC.loader
smoke = module_from_spec(SPEC)
SPEC.loader.exec_module(smoke)


def test_active_mission_mode_uses_typed_mode_registry():
    state = {
        "mission_active": True,
        "owned_mode": "wrong-fallback",
        "modes": [
            {"mode_key": "inspection_demo", "active": False},
            {"mode_key": "reach_cable", "active": True},
        ],
    }
    assert smoke.active_mission_mode(state) == "reach_cable"


def test_operation_completion_rejects_failed_terminal_event():
    state = {
        "active_operation_id": None,
        "latest": {"operation_active": False, "operation_events": [{"status": "failed", "message": "planner failed"}]},
    }
    with pytest.raises(smoke.SmokeFailure, match="planner failed"):
        smoke.operation_finished(state)


def test_operation_completion_understands_typed_result_events():
    succeeded = {
        "active_operation_id": None,
        "latest": {
            "operation_active": False,
            "operation_events": [{"event_type": "result", "payload": {"result": {"success": True, "status": 4}}}],
        },
    }
    rejected = {
        "active_operation_id": None,
        "latest": {
            "operation_active": False,
            "operation_events": [
                {
                    "event_type": "result",
                    "payload": {"result": {"success": False, "status": "rejected", "error": "mode inactive"}},
                }
            ],
        },
    }

    assert smoke.operation_finished(succeeded)
    with pytest.raises(smoke.SmokeFailure, match="mode inactive"):
        smoke.operation_finished(rejected)


def test_battery_assertions_require_directional_change():
    smoke.assert_battery_depleted({"battery_remaining": 0.5}, {"battery_remaining": 0.49})
    smoke.assert_battery_charged({"battery_remaining": 0.49}, {"battery_remaining": 0.51})
    with pytest.raises(smoke.SmokeFailure, match="deplete"):
        smoke.assert_battery_depleted({"battery_remaining": 0.5}, {"battery_remaining": 0.5})
    with pytest.raises(smoke.SmokeFailure, match="charge"):
        smoke.assert_battery_charged({"battery_remaining": 0.5}, {"battery_remaining": 0.5})


def test_battery_increased_requires_a_telemetry_significant_delta():
    before = {"battery_remaining": 0.5}

    assert smoke.battery_increased(before, {"battery_remaining": 0.503})
    assert not smoke.battery_increased(before, {"battery_remaining": 0.501})


def test_overview_completion_requires_powerline_and_exact_two_pylons():
    valid = {"valid": True, "pylon_overview": {"valid": True, "pylon_count": 2}}
    assert smoke.overviews_complete(valid)
    assert not smoke.overviews_complete({**valid, "valid": False})
    assert not smoke.overviews_complete({"valid": True, "pylon_overview": {"valid": True, "pylon_count": 1}})


@pytest.mark.parametrize(
    "state",
    [
        {"status": "custom_operation_active"},
        {"latest": {"control_owner": "custom_operation"}},
    ],
)
def test_operation_mode_active_recognizes_existing_control(state):
    assert smoke.operation_mode_active(state)


def test_operation_mode_active_rejects_unowned_state():
    assert not smoke.operation_mode_active({"status": "inactive", "latest": {"control_owner": None}})
    assert not smoke.operation_mode_active({"status": "custom_operation_idle", "latest": {"control_owner": "unknown"}})


def test_request_ids_do_not_replay_between_runs():
    first = smoke.build_request_id("run-a", 27, "inspection-arm")
    second = smoke.build_request_id("run-b", 27, "inspection-arm")

    assert first == "smoke-run-a-27-inspection-arm"
    assert first != second


def test_configuration_revision_requires_integer_revision():
    assert smoke.configuration_revision(
        {"latest": {"manifest": {"status": {"tuning_revision": 17}}}}
    ) == 17
    with pytest.raises(smoke.SmokeFailure, match="tuning revision"):
        smoke.configuration_revision(
            {"latest": {"manifest": {"status": {"tuning_revision": True}}}}
        )


@pytest.mark.parametrize("active_flag", ["run_mutating_workflows", "run_flight_commands", "run_inspection_cycle"])
def test_any_state_changing_workflow_requires_failure_recovery(active_flag):
    args = SimpleNamespace(
        run_mutating_workflows=False,
        run_flight_commands=False,
        run_inspection_cycle=False,
    )
    setattr(args, active_flag, True)

    assert smoke.recovery_required(args)


def test_read_only_workflow_does_not_request_vehicle_recovery():
    args = SimpleNamespace(
        run_mutating_workflows=False,
        run_flight_commands=False,
        run_inspection_cycle=False,
    )

    assert not smoke.recovery_required(args)


def test_hil_profile_is_an_explicit_smoke_target(monkeypatch, tmp_path):
    # The Pi is this computer's stored host (iii host set), never a built-in name.
    for name in ("III_HIL_PI_ENDPOINT", "III_HIL_PI_ADDRESS", "III_RUNTIME_API_URL"):
        monkeypatch.delenv(name, raising=False)
    host_file = tmp_path / "host.json"
    monkeypatch.setenv("III_STORED_HOST_FILE", str(host_file))
    with pytest.raises(SystemExit, match="no Pi host is set"):
        smoke.parse_args(["--expected-profile", "hil"])
    host_file.write_text('{"schema": "iii.stored-host/v1", "host": "10.42.0.15"}')

    args = smoke.parse_args(["--expected-profile", "hil"])

    assert args.expected_profile == "hil"
    assert args.pi_host is None
    assert args.runtime_url == "http://10.42.0.15:8765"


def test_hil_runtime_url_defaults_to_inherited_pi_hostname_without_api_url(monkeypatch):
    monkeypatch.setenv("III_HIL_PI_ENDPOINT", "pi.example")
    monkeypatch.delenv("III_RUNTIME_API_URL", raising=False)

    args = smoke.parse_args(["--expected-profile", "hil"])

    assert args.runtime_url == "http://pi.example:8765"


def test_explicit_hil_host_overrides_inherited_target(monkeypatch):
    monkeypatch.setenv("III_HIL_PI_ENDPOINT", "inherited.local")
    monkeypatch.setenv("III_HIL_PI_ADDRESS", "10.42.0.15")
    monkeypatch.setenv("III_RUNTIME_API_URL", "http://inherited.local:8765")

    args = smoke.parse_args(["--expected-profile", "hil", "--host", "192.0.2.40"])

    assert args.pi_host == "192.0.2.40"
    assert args.runtime_url == "http://192.0.2.40:8765"


def test_hil_route_resolution_uses_host_route_source(monkeypatch):
    monkeypatch.setattr(smoke.socket, "getaddrinfo", lambda *args: [(None, None, None, None, ("192.0.2.40", 0))])
    monkeypatch.setattr(
        smoke.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="192.0.2.40 dev wlan0 src 192.0.2.10\n", stderr=""),
    )
    monkeypatch.delenv("III_HIL_WORKSTATION_ADDRESS", raising=False)
    monkeypatch.setattr(smoke.socket, "create_connection", lambda *args, **kwargs: nullcontext())

    assert smoke.resolve_hil_network("pi.example") == ("192.0.2.40", "192.0.2.10")


def test_hil_route_resolution_skips_unreachable_first_dns_address(monkeypatch):
    monkeypatch.setattr(
        smoke.socket,
        "getaddrinfo",
        lambda *args: [
            (None, None, None, None, ("10.42.0.15", 0)),
            (None, None, None, None, ("192.168.1.251", 0)),
        ],
    )
    monkeypatch.setattr(
        smoke.subprocess,
        "run",
        lambda command, **kwargs: SimpleNamespace(
            returncode=0,
            stdout=f"{command[-1]} dev eth0 src 192.168.1.10\n",
            stderr="",
        ),
    )
    attempts = []

    def connect(address, timeout):
        attempts.append((address, timeout))
        if address[0] == "10.42.0.15":
            raise OSError("unreachable stale address")
        return nullcontext()

    monkeypatch.setattr(smoke.socket, "create_connection", connect)
    monkeypatch.delenv("III_HIL_WORKSTATION_ADDRESS", raising=False)

    assert smoke.resolve_hil_network("pi.example") == ("192.168.1.251", "192.168.1.10")
    assert attempts == [(('10.42.0.15', 22), 0.75), (('192.168.1.251', 22), 0.75)]


def test_hil_route_resolution_rejects_workstation_override_for_another_link(monkeypatch):
    monkeypatch.setattr(smoke.socket, "getaddrinfo", lambda *args: [(None, None, None, None, ("192.0.2.40", 0))])
    monkeypatch.setattr(
        smoke.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="192.0.2.40 dev wlan0 src 192.0.2.10\n", stderr=""),
    )
    monkeypatch.setenv("III_HIL_WORKSTATION_ADDRESS", "10.42.0.1")

    with pytest.raises(smoke.SmokeFailure, match="does not match route"):
        smoke.resolve_hil_network("pi.example")


def test_smoke_hil_target_is_selected_from_explicit_argument(monkeypatch, tmp_path):
    monkeypatch.setattr(smoke, "resolve_hil_network", lambda host: ("192.0.2.40", "192.0.2.10"))
    args = smoke.parse_args(["--expected-profile", "hil", "--host", "pi.example", "--workspace", str(tmp_path)])

    runner = smoke.SmokeRunner(args)

    assert (runner.pi_host, runner.pi_address, runner.workstation_address) == (
        "pi.example",
        "192.0.2.40",
        "192.0.2.10",
    )


def test_hil_mcp_child_receives_selected_peer_and_route_source(monkeypatch, tmp_path):
    monkeypatch.setenv("III_HIL_ROS_DOMAIN_ID", "42")
    monkeypatch.setenv("III_HIL_GZ_PARTITION", "test-partition")
    runner = object.__new__(smoke.SmokeRunner)
    runner.workspace = tmp_path
    runner.artifacts = tmp_path / "artifacts"
    runner.args = SimpleNamespace(expected_profile="hil")
    runner.pi_host = "pi.example"
    runner.pi_address = "192.0.2.40"
    runner.workstation_address = "192.0.2.10"
    runner.record_structured_artifact = lambda *_args, **_kwargs: None
    results = iter(
        [
            SimpleNamespace(returncode=0, stdout="container-id\n", stderr=""),
            SimpleNamespace(returncode=0, stdout='{"success":true}', stderr=""),
        ]
    )
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return next(results)

    monkeypatch.setattr(smoke.subprocess, "run", run)

    runner.call_sim_mcp("runtime.status", {}, artifact_name="status")

    child = calls[1][-1]
    assert "III_HIL_PI_ENDPOINT=pi.example" in child
    assert "III_HIL_PI_ADDRESS=192.0.2.40" in child
    assert "III_RUNTIME_API_URL=http://pi.example:8765" in child
    assert "RMW_IMPLEMENTATION=rmw_fastrtps_cpp" in child
    assert "FASTDDS_BUILTIN_TRANSPORTS=UDPv4" in child


def test_hil_smoke_passes_host_to_fixture_resolver(monkeypatch, tmp_path):
    runner = object.__new__(smoke.SmokeRunner)
    runner.workspace = tmp_path
    runner.artifacts = tmp_path
    runner.args = SimpleNamespace(fixture_resolver="resolver", expected_profile="hil")
    runner.pi_host = "pi.example"
    calls = []

    def run(command, **_kwargs):
        calls.append(command)
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"success": True, "data": {"target_source": "gazebo_ground_truth_mapped_to_live_ros_world"}}),
            stderr="",
        )

    monkeypatch.setattr(smoke.subprocess, "run", run)

    runner.resolve_fixture("fixture")

    assert calls[0][calls[0].index("--host") + 1] == "pi.example"


def test_sim_smoke_keeps_pi_target_unset(monkeypatch):
    monkeypatch.setenv("III_HIL_PI_ENDPOINT", "pi.example")

    args = smoke.parse_args([])

    assert args.expected_profile == "sim"
    assert args.pi_host is None


def test_cable_aware_fixture_preserves_recorded_clearance_altitude():
    assert smoke.fixture_flight_altitude(0.611, cable_aware=True) == 0.611
    assert smoke.fixture_flight_altitude(0.611, cable_aware=False) == pytest.approx(0.671)


def test_default_http_timeout_exceeds_proxy_operation_budget(monkeypatch):
    monkeypatch.delenv("III_GUI_V2_E2E_HTTP_TIMEOUT_SEC", raising=False)

    args = smoke.parse_args([])

    assert args.http_timeout_s > 180.0


def test_flight_workflow_waits_for_stable_arming_readiness_before_dispatch():
    runner = object.__new__(smoke.SmokeRunner)
    calls = []

    def wait_for_stable(name, path, headers, predicate, **kwargs):
        calls.append(("wait", name, path, kwargs))
        ready = {
            "arming_checks_passed": True,
            "latest": {"command_transport": {"command_available": True}},
            "armed": True,
            "in_air": True,
            "nav_state": "hold",
            "telemetry_fields": {
                "armed": {
                    "value": True,
                    "freshness": "fresh",
                    "source_availability": "available",
                    "disagreement": False,
                },
                "in_air": {
                    "value": True,
                    "freshness": "fresh",
                    "source_availability": "available",
                    "disagreement": False,
                },
                "nav_state": {
                    "value": "hold",
                    "freshness": "fresh",
                    "source_availability": "available",
                    "disagreement": False,
                },
            },
        }
        if name == "px4-landed-disarmed":
            ready["armed"] = False
            ready["in_air"] = False
            ready["telemetry_fields"]["armed"]["value"] = False
            ready["telemetry_fields"]["in_air"]["value"] = False
        assert predicate(ready)
        return ready

    runner.wait_for_stable_state = wait_for_stable
    runner.wait_for_state = lambda *args, **kwargs: calls.append(("wait_state", args[0]))
    runner.dispatch_command = lambda name, command_id, parameters, headers: calls.append(
        ("dispatch", name, command_id)
    )

    runner.run_flight_commands({})

    assert calls[0][0:3] == ("wait", "px4-arming-ready", "/proxy/vehicle/status")
    assert calls[0][3]["consecutive_samples"] == 3
    assert calls[1] == ("dispatch", "px4-arm", "px4.arm")


def test_frontend_url_uses_provisioned_gc_port(monkeypatch):
    monkeypatch.delenv("III_GC_FRONTEND_URL", raising=False)
    monkeypatch.setenv("III_GC_FRONTEND_PORT", "5173")

    args = smoke.parse_args([])

    assert args.frontend_url == "http://127.0.0.1:5173"


def test_frontend_session_payload_matches_browser_storage_contract():
    payload = smoke.frontend_session_payload(
        token="token",
        endpoint_id="endpoint",
        runtime_name="Sim Runtime",
        runtime_id="runtime-sim",
        system_id="aircraft-sim",
        profile="sim",
    )

    assert payload == {
        "token": "token",
        "endpointId": "endpoint",
        "runtimeName": "Sim Runtime",
        "runtimeId": "runtime-sim",
        "systemId": "aircraft-sim",
        "profile": "sim",
    }


def test_retryable_command_retries_with_unique_attempt_names_until_accepted():
    runner = object.__new__(smoke.SmokeRunner)
    calls = []
    results = iter(
        [
            {"accepted": False, "rejection": {"retryable": True, "message": "settling"}},
            {"accepted": True},
        ]
    )

    def dispatch(name, *_args, **_kwargs):
        calls.append(name)
        return next(results)

    runner.dispatch_command = dispatch
    result = runner.dispatch_retryable_command(
        "pylon-capture", "pylon.capture_current", {"pylon_id": 1}, {}, timeout_s=1, interval_s=0
    )

    assert result["accepted"] is True
    assert calls == ["pylon-capture-attempt-1", "pylon-capture-attempt-2"]


def test_retryable_command_fails_immediately_on_non_retryable_rejection():
    runner = object.__new__(smoke.SmokeRunner)
    runner.dispatch_command = lambda *_args, **_kwargs: {
        "accepted": False,
        "rejection": {"retryable": False, "message": "invalid pylon id"},
    }

    with pytest.raises(smoke.SmokeFailure, match="invalid pylon id"):
        runner.dispatch_retryable_command(
            "pylon-capture", "pylon.capture_current", {"pylon_id": 3}, {}, timeout_s=1, interval_s=0
        )


def test_configuration_retry_refreshes_revision_after_compare_and_swap_race():
    runner = object.__new__(smoke.SmokeRunner)
    states = iter(
        [
            {
                "latest": {
                    "manifest": {
                        "status": {"tuning_revision": 1},
                        "nodes": [
                            {"groups": [{"parameters": [{"name": "/safe", "current_value": 1.0}]}]}
                        ],
                    },
                }
            },
            {
                "latest": {
                    "manifest": {
                        "status": {"tuning_revision": 2},
                        "nodes": [
                            {"groups": [{"parameters": [{"name": "/safe", "current_value": 1.0}]}]}
                        ],
                    },
                }
            },
        ]
    )
    runner.get_state = lambda *_args: next(states)
    calls = []

    def dispatch(_name, _command, parameters, *_args, **_kwargs):
        calls.append(parameters)
        if len(calls) == 1:
            return {
                "accepted": False,
                "rejection": {
                    "code": "forbidden",
                    "message": "stale expected revision",
                    "retryable": False,
                },
            }
        return {"accepted": True}

    runner.dispatch_command = dispatch
    result = runner.apply_configuration_edit_with_retry(
        "configuration-apply",
        {"node_id": "node", "name": "/safe", "value": 1.1},
        {},
        timeout_s=1,
        interval_s=0,
    )

    assert result["accepted"] is True
    assert [call["expected_revision"] for call in calls] == [1, 2]


def test_mutating_smoke_accepts_expected_missing_sensor_degradation():
    runner = object.__new__(smoke.SmokeRunner)
    runner.args = SimpleNamespace(expected_profile="hil")
    calls = []

    def dispatch(name, command_id, parameters, headers, require_accepted=True):
        calls.append((command_id, parameters, require_accepted))
        if command_id == "powerline.overview.update":
            return {
                "accepted": False,
                "rejection": {
                    "code": "degraded_state",
                    "message": "at least 4 live powerline lines are required; mapper has no overview",
                },
            }
        return {"accepted": True}

    runner.dispatch_command = dispatch
    runner.get_state = lambda *_args, **_kwargs: {"recording": {"active": False, "error": None}}
    runner.round_trip_safe_configuration_parameter = lambda _headers: None
    runner.run_mutating_workflows({})

    assert calls[0] == ("runtime.boot", {"profile": "hil"}, True)
    assert any(command_id == "powerline.overview.update" and not required for command_id, _, required in calls)
    assert any(command_id == "custom_operation.hover.start" and not required for command_id, _, required in calls)
    assert all(
        require_accepted
        for command_id, _, require_accepted in calls
        if command_id not in smoke.EXPECTED_BENCH_DEGRADED_COMMANDS
    )


def test_mutating_smoke_refuses_a_recorder_error():
    runner = object.__new__(smoke.SmokeRunner)
    runner.args = SimpleNamespace(expected_profile="hil")
    runner.dispatch_command = lambda *_args, **_kwargs: pytest.fail("no command after a recorder error")
    runner.get_state = lambda *_args, **_kwargs: {"recording": {"active": False, "error": "disk full"}}

    with pytest.raises(smoke.SmokeFailure, match="disk full"):
        runner.run_mutating_workflows({})


def test_mutating_smoke_never_starts_or_stops_a_recording():
    command_ids = [command_id for _, command_id, _ in smoke.MUTATING_WORKFLOW_COMMANDS]

    assert "rosbag.start" not in command_ids
    assert "rosbag.stop" not in command_ids
    assert "flight_data.list" in command_ids
    assert command_ids.index("powerline.overview.update") < command_ids.index("perception.pl_mapper.stop")


def test_mission_flights_are_found_open_or_closed_in_the_run_window():
    since = smoke.datetime(2026, 12, 2, 10, 0, 0, 400000, tzinfo=smoke.timezone.utc)
    state = {
        "flight": {"id": "2026-12-02_10-05-00Z", "missions": ["inspection-production"]},
        "recording": {"size_bytes": 10},
        "flights": [
            {"id": "2026-12-02_09-00-00Z", "ended_at": "2026-12-02T09:30:00Z", "missions": ["inspection-production"],
             "rosbag_size_bytes": 10},
            {"id": "2026-12-02_09-50-00Z", "ended_at": "2026-12-02T10:04:00Z", "missions": ["inspection-production"],
             "rosbag_size_bytes": 10},
            {"id": "2026-12-02_09-55-00Z", "ended_at": "2026-12-02T10:04:30Z", "missions": [], "rosbag_size_bytes": 10},
            {"id": "2026-12-02_10-05-00Z", "ended_at": None, "missions": ["inspection-production"],
             "rosbag_size_bytes": 10},
        ],
    }

    assert [row["id"] for row in smoke.mission_flights(state, since=since)] == [
        "2026-12-02_10-05-00Z",
        "2026-12-02_09-50-00Z",
    ]
    assert smoke.mission_flights({"flight": {"missions": ["x"]}, "recording": {"size_bytes": 0}}, since=since) == []


def test_inspection_cycle_locates_the_mission_recording_instead_of_stopping_one():
    source = SCRIPT.read_text(encoding="utf-8")

    assert '"rosbag.stop"' not in source
    assert '"rosbag.start"' not in source
    assert "inspection-mission-recording-retained" in source


def test_custom_operation_smoke_start_carries_hold_confirmation():
    _, _, parameters = next(
        command
        for command in smoke.MUTATING_WORKFLOW_COMMANDS
        if command[1] == "custom_operation.hover.start"
    )

    assert parameters["hold_confirmed"] is True


def test_concurrent_heartbeats_are_serialized():
    runner = object.__new__(smoke.SmokeRunner)
    runner.args = SimpleNamespace(proxy_url="http://proxy")
    runner._last_heartbeat_at = 0.0
    runner._heartbeat_lock = threading.Lock()
    calls = []
    runner.http_json = lambda *args, **kwargs: calls.append((args, kwargs))

    threads = [threading.Thread(target=runner.heartbeat, args=({},)) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(calls) == 1


def test_telemetry_field_match_requires_fresh_agreeing_evidence():
    valid = {
        "telemetry_fields": {
            "armed": {
                "value": True,
                "freshness": "fresh",
                "source_availability": "available",
                "disagreement": False,
            }
        }
    }

    assert smoke.telemetry_field_matches(valid, "armed", True)
    assert not smoke.telemetry_field_matches(valid, "armed", False)
    assert not smoke.telemetry_field_matches(
        {
            "telemetry_fields": {
                "armed": {
                    **valid["telemetry_fields"]["armed"],
                    "disagreement": True,
                }
            }
        },
        "armed",
        True,
    )


def test_landed_safe_state_requires_fresh_disarmed_and_not_in_air_evidence():
    state = {
        "armed": False,
        "in_air": False,
        "telemetry_fields": {
            "armed": {
                "value": False,
                "freshness": "fresh",
                "source_availability": "available",
                "disagreement": False,
            },
            "in_air": {
                "value": False,
                "freshness": "fresh",
                "source_availability": "available",
                "disagreement": False,
            },
        },
    }

    assert smoke.vehicle_landed_and_disarmed(state)
    assert not smoke.vehicle_landed_and_disarmed({**state, "armed": True})


def test_flight_smoke_waits_for_fused_state_between_commands():
    runner = object.__new__(smoke.SmokeRunner)
    events = []

    runner.dispatch_command = lambda name, command_id, parameters, headers: events.append(
        ("command", name, command_id)
    )

    def wait_stable(name, path, headers, predicate, **kwargs):
        states = {
            "px4-arming-ready": {
                "arming_checks_passed": True,
                "latest": {"command_transport": {"command_available": True}},
            },
            "px4-armed": {
                "armed": True,
                "telemetry_fields": {
                    "armed": {
                        "value": True,
                        "freshness": "fresh",
                        "source_availability": "available",
                        "disagreement": False,
                    }
                },
            },
            "px4-landed-disarmed": {
                "armed": False,
                "in_air": False,
                "telemetry_fields": {
                    "armed": {
                        "value": False,
                        "freshness": "fresh",
                        "source_availability": "available",
                        "disagreement": False,
                    },
                    "in_air": {
                        "value": False,
                        "freshness": "fresh",
                        "source_availability": "available",
                        "disagreement": False,
                    },
                },
            },
            "px4-holding": {
                "nav_state": "hold",
                "in_air": True,
                "telemetry_fields": {
                    "nav_state": {
                        "value": "hold",
                        "freshness": "fresh",
                        "source_availability": "available",
                        "disagreement": False,
                    }
                },
            },
        }
        state = states[name]
        assert predicate(state)
        events.append(("stable", name))
        return state

    def wait(name, path, headers, predicate, **kwargs):
        states = {
            "px4-airborne": {
                "armed": True,
                "in_air": True,
                "telemetry_fields": {
                    "in_air": {
                        "value": True,
                        "freshness": "fresh",
                        "source_availability": "available",
                        "disagreement": False,
                    }
                },
            },
        }
        state = states[name]
        assert predicate(state)
        events.append(("state", name))
        return state

    runner.wait_for_stable_state = wait_stable
    runner.wait_for_state = wait

    runner.run_flight_commands({})

    assert events == [
        ("stable", "px4-arming-ready"),
        ("command", "px4-arm", "px4.arm"),
        ("stable", "px4-armed"),
        ("command", "px4-takeoff", "px4.takeoff"),
        ("state", "px4-airborne"),
        ("command", "px4-hold", "px4.hold"),
        ("stable", "px4-holding"),
        ("command", "px4-land", "px4.land"),
        ("stable", "px4-landed-disarmed"),
    ]


def test_operation_completion_can_be_scoped_to_exact_action():
    state = {
        "active_operation_id": None,
        "latest": {
            "operation_active": False,
            "operation_events": [
                {
                    "event_type": "result",
                    "operation_id": "old-action",
                    "payload": {"result": {"success": True}},
                },
                {
                    "event_type": "result",
                    "operation_id": "new-action",
                    "payload": {"result": {"success": True}},
                },
            ],
        },
    }

    assert smoke.operation_started_or_finished(state, "new-action")
    assert smoke.operation_finished(state, operation_id="new-action")
    assert not smoke.operation_finished(state, operation_id="missing-action")


def test_fixture_resolution_rejects_stored_ros_fallback(tmp_path, monkeypatch):
    runner = object.__new__(smoke.SmokeRunner)
    runner.workspace = tmp_path
    runner.artifacts = tmp_path
    runner.args = SimpleNamespace(
        fixture_resolver="resolver",
        expected_profile="sim",
    )
    result = SimpleNamespace(
        returncode=0,
        stdout='{"success":true,"data":{"target_source":"stored_ros_world_pose"}}',
        stderr="",
    )
    monkeypatch.setattr(smoke.subprocess, "run", lambda *_args, **_kwargs: result)

    with pytest.raises(smoke.SmokeFailure, match="non-authoritative source"):
        runner.resolve_fixture("fixture")


def test_fixture_resolution_preserves_authoritative_mapped_pose(tmp_path, monkeypatch):
    runner = object.__new__(smoke.SmokeRunner)
    runner.workspace = tmp_path
    runner.artifacts = tmp_path
    runner.args = SimpleNamespace(fixture_resolver="resolver", expected_profile="sim")
    target = {
        "target_source": "gazebo_ground_truth_mapped_to_live_ros_world",
        "frame_id": "world",
        "x": 1.0,
        "y": 2.0,
        "z": 0.67,
        "yaw": 0.25,
        "live_mapping": {"offset": {"z": 0.06}},
    }
    result = SimpleNamespace(
        returncode=0,
        stdout=json.dumps({"success": True, "data": target}),
        stderr="",
    )
    monkeypatch.setattr(smoke.subprocess, "run", lambda *_args, **_kwargs: result)

    assert runner.resolve_fixture("fixture") == target


def test_fixture_application_accepts_authoritative_setup_evidence(tmp_path, monkeypatch):
    runner = object.__new__(smoke.SmokeRunner)
    runner.workspace = tmp_path
    runner.artifacts = tmp_path
    runner.args = SimpleNamespace(fixture_resolver="resolver", expected_profile="sim")
    target = {
        "setup_only": True,
        "fixture_id": "pos_pylon_1",
        "gazebo_world": "hca_full_pylon_setup",
        "gazebo_model": "d4s_dc_drone_0",
        "gazebo_pose": {"x": 1.0, "y": 2.0, "z": 3.0, "yaw": 0.25},
    }
    result = SimpleNamespace(
        returncode=0,
        stdout=json.dumps({"success": True, "data": target}),
        stderr="",
    )
    monkeypatch.setattr(smoke.subprocess, "run", lambda *_args, **_kwargs: result)

    assert runner.resolve_fixture("pos_pylon_1", apply=True) == target


def test_fixture_application_rejects_missing_setup_evidence(tmp_path, monkeypatch):
    runner = object.__new__(smoke.SmokeRunner)
    runner.workspace = tmp_path
    runner.artifacts = tmp_path
    runner.args = SimpleNamespace(fixture_resolver="resolver", expected_profile="sim")
    result = SimpleNamespace(
        returncode=0,
        stdout=json.dumps({"success": True, "data": {"setup_only": True}}),
        stderr="",
    )
    monkeypatch.setattr(smoke.subprocess, "run", lambda *_args, **_kwargs: result)

    with pytest.raises(smoke.SmokeFailure, match="authoritative Gazebo setup evidence"):
        runner.resolve_fixture("pos_pylon_1", apply=True)


def test_acceptance_rosbag_topics_exclude_bulk_sensor_streams():
    assert "/mission/status" in smoke.INSPECTION_EVIDENCE_TOPICS
    assert "/perception/pl_mapper/powerline" in smoke.INSPECTION_EVIDENCE_TOPICS
    assert all("image" not in topic for topic in smoke.INSPECTION_EVIDENCE_TOPICS)
    assert all("points" not in topic for topic in smoke.INSPECTION_EVIDENCE_TOPICS)


def test_visible_live_line_count_uses_provider_visibility_contract():
    state = {
        "live_geometry": {
            "lines": [
                {"id": 1, "in_field_of_view": True},
                {"id": 2, "in_field_of_view": False},
                {"id": 3, "in_field_of_view": True},
                {"id": 4},
            ]
        }
    }

    assert smoke.visible_live_line_count(state) == 2


def test_seed_sim_pylon_overview_uses_mapped_fixtures_without_applying_them():
    runner = object.__new__(smoke.SmokeRunner)
    resolutions = []
    calls = []
    artifacts = []
    runner.resolve_fixture = lambda fixture_id, **kwargs: resolutions.append((fixture_id, kwargs)) or {
        "x": 10.0 + len(resolutions),
        "y": 20.0 + len(resolutions),
        "target_source": "gazebo_ground_truth_mapped_to_live_ros_world",
    }
    runner.call_sim_mcp = lambda tool, arguments, **kwargs: calls.append((tool, arguments, kwargs)) or {"success": True}
    runner.record_structured_artifact = lambda name, value: artifacts.append((name, value))

    runner.seed_sim_pylon_overview(("pos_pylon_1", "pos_pylon_2"))

    assert resolutions == [("pos_pylon_1", {}), ("pos_pylon_2", {})]
    assert [tool for tool, _, _ in calls] == [
        "perception.clear_pylon_overview",
        "perception.store_pylon_overview",
        "perception.store_pylon_overview",
    ]
    assert calls[1][1]["pylon_id"] == 1
    assert calls[2][1]["pylon_id"] == 2
    assert all(value["setup_only"] for _, value in artifacts)


def test_configuration_helpers_require_authoritative_manifest_and_find_parameter():
    parameter = {
        "node_id": "trajectory_generator",
        "name": "/control/trajectory_interpolator/interpolation_avg_velocity_m_s",
        "current_value": 0.5,
        "persisted_value": 0.5,
    }
    state = {
        "source_availability": "available",
        "latest": {
            "manifest": {
                "status": {"configuration_server_available": True},
                "nodes": [{"groups": [{"parameters": [parameter]}]}],
            }
        },
    }

    assert smoke.configuration_manifest_available(state)
    assert smoke.configuration_parameter(state, parameter["name"]) == parameter
    assert smoke.numeric_values_match(0.5, 0.5)
    assert not smoke.numeric_values_match(True, 1.0)
    assert not smoke.configuration_manifest_available({"source_availability": "unavailable"})


def test_inspection_battery_reset_uses_workspace_container_and_records_evidence(tmp_path, monkeypatch):
    runner = object.__new__(smoke.SmokeRunner)
    runner.workspace = tmp_path
    runner.artifacts = tmp_path
    runner.args = SimpleNamespace(expected_profile="hil")
    runner.pi_host = "iii.local"
    runner.pi_address = "192.0.2.40"
    runner.workstation_address = "192.0.2.10"
    runner.step_index = 0
    runner.summary = {"steps": []}
    calls = []
    results = iter(
        [
            SimpleNamespace(returncode=0, stdout="container-id\n", stderr=""),
            SimpleNamespace(
                returncode=0,
                stdout=json.dumps({"success": True, "message": "reset", "data": {"observed_remaining_pct": 100.0}}),
                stderr="",
            ),
        ]
    )

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return next(results)

    monkeypatch.setattr(smoke.subprocess, "run", run)

    runner.reset_sim_battery(100.0)

    assert calls[0][0][:3] == ["docker", "ps", "--filter"]
    assert calls[1][0][:5] == ["docker", "exec", "--user", "iii", "container-id"]
    assert "battery.reset" in calls[1][0][-1]
    assert "--px4-system-address udpin://0.0.0.0:14551" in calls[1][0][-1]
    assert "III_MAVSDK_SERVER_PORT=50052" in calls[1][0][-1]
    assert json.loads((tmp_path / "01-inspection-battery-reset.json").read_text())["success"] is True


def test_simulated_battery_reset_visibility_allows_accelerated_discharge():
    state = {
        "battery_remaining": 0.905,
        "telemetry_fields": {
            "battery_remaining": {"freshness": "fresh", "source_availability": "available"}
        },
    }

    assert smoke.simulated_battery_reset_visible(state, 100.0)
    state["battery_remaining"] = 0.84
    assert not smoke.simulated_battery_reset_visible(state, 100.0)
    state["battery_remaining"] = 0.95
    state["telemetry_fields"]["battery_remaining"]["freshness"] = "stale"
    assert not smoke.simulated_battery_reset_visible(state, 100.0)


def test_hil_battery_reset_accepts_only_exact_px4_token_acknowledgement():
    accepted = {
        "success": False,
        "message": "battery reset was acknowledged but no battery status was observed",
        "data": {
            "reset_token": 7,
            "acknowledgement_token": 7,
            "target_remaining_pct": 65.0,
            "initial_percentage_parameter": {"param_value": 65.0},
            "battery_after": None,
            "observed_remaining_pct": None,
        },
    }

    assert smoke.acknowledged_hil_battery_reset(accepted)
    assert not smoke.acknowledged_hil_battery_reset(
        {**accepted, "data": {**accepted["data"], "acknowledgement_token": 6}}
    )
    assert not smoke.acknowledged_hil_battery_reset(
        {**accepted, "message": "parameter transport failed"}
    )


def test_mission_modes_selectable_requires_every_registered_px4_bit():
    mission = {
        "modes": [
            {"mode_id": 23, "registered": True},
            {"mode_id": 24, "registered": True},
            {"mode_id": 25, "registered": True},
            {"mode_id": 26, "registered": True},
        ]
    }
    vehicle = {
        "latest": {
            "ros_uxrce": {
                "raw": {
                    "vehicle_status": {
                        "can_set_nav_states_mask": sum(1 << mode_id for mode_id in range(23, 27))
                    }
                }
            }
        }
    }

    assert smoke.mission_modes_selectable(vehicle, mission)
    vehicle["latest"]["ros_uxrce"]["raw"]["vehicle_status"]["can_set_nav_states_mask"] &= ~(1 << 24)
    assert not smoke.mission_modes_selectable(vehicle, mission)
    assert not smoke.mission_modes_selectable({}, mission)
    assert not smoke.mission_modes_selectable(vehicle, {"modes": []})


def test_select_chromium_page_matches_frontend_origin():
    pages = [
        {"type": "page", "url": "chrome://newtab/", "id": "newtab"},
        {"type": "page", "url": "http://127.0.0.1:5174/mission", "id": "frontend"},
    ]

    assert smoke.select_chromium_page(pages, "http://127.0.0.1:5174")["id"] == "frontend"
    assert smoke.select_chromium_page(pages, "http://127.0.0.1:9999") is None
