"""PX4 parameter baselines: the design and safety rules every baseline must keep.

The values of the baselines come from the flight controller
(`iii px4 param-baseline --adopt`), so these tests never pin a value to a
snapshot or a date. They hold what must stay true whatever the flight
controller carries: the Pi endpoints and the ROS domain provisioning creates,
the dual-RTK GNSS estimator outdoors and the vision-only estimator in the lab,
the DroneCAN battery, the failsafes, the motor outputs, the tilt margin over
the hover thrust, and that real and opti_track configure the same aircraft.
"""

from __future__ import annotations

import ipaddress
import math
from pathlib import Path
import sys

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/III-Drone-Contracts"))

from iii_drone_contracts.px4_parameters import (  # noqa: E402
    BASELINE_DIRECTORY,
    BASELINE_FILES,
    SAME_AIRCRAFT,
    SNAPSHOT_DIRECTORY,
    baseline_rows,
    load_baseline,
    parse_baseline,
)

VARS = yaml.safe_load(
    (ROOT / "deployment/ansible/vars/raspberry-pi-5-noble-arm64.yml").read_text(encoding="utf-8")
)
PI_ADDRESS = int(ipaddress.IPv4Interface(VARS["iii_px4_host_address"]).ip)
TRANSPORT_PREFIXES = ("UXRCE_DDS_", "MAV_2_")
AIRCRAFT = ("real", "opti_track")

# Parameters both aircraft baselines hold with different values on purpose.
# Every other parameter they share must be equal: it is the same aircraft.
DIFFER_BY_DESIGN = {
    # Estimator: OptiTrack external vision in the lab, dual-RTK GNSS outdoors.
    "EKF2_EV_CTRL": "external vision fused in the lab (position and yaw), not outdoors",
    "EKF2_HGT_REF": "height reference: vision in the lab, GNSS outdoors",
    "EKF2_GPS_CTRL": "GNSS fused outdoors only (with the dual-antenna heading)",
    "SYS_HAS_GPS": "GNSS receivers required outdoors only",
    "EKF2_EVP_NOISE": "vision position noise floor for OptiTrack; vision is off outdoors",
    "EKF2_EVA_NOISE": "vision yaw noise floor for OptiTrack; vision is off outdoors",
    "EKF2_EV_DELAY": "OptiTrack-to-PX4 latency measured in the lab; no vision outdoors",
    "EKF2_NOAID_TOUT": "dead reckoning without aiding: 1 s without vision, 5 s without GNSS",
    # Failsafes and arming.
    "NAV_RCL_ACT": "RC loss: Land in the lab, no action outdoors",
    "COM_POS_FS_EPH": "position loss threshold: OptiTrack accuracy in the lab, GNSS outdoors",
    "MIS_TAKEOFF_ALT": "takeoff altitude under the cage roof, higher outdoors",
    "COM_ARM_WO_GPS": "a failing GNSS check: only a warning indoors, denies arming outdoors",
    # Speed and tilt limits: tight for the cage, looser outdoors.
    "MPC_XY_VEL_MAX": "horizontal speed limit for the cage",
    "MPC_XY_CRUISE": "horizontal cruise speed for the cage",
    "MPC_VEL_MANUAL": "manual horizontal speed for the cage",
    "MPC_Z_VEL_MAX_UP": "climb speed limit for the cage",
    "MPC_Z_V_AUTO_UP": "automatic climb speed for the cage",
    "MPC_Z_VEL_MAX_DN": "descent speed limit for the cage",
    "MPC_Z_V_AUTO_DN": "automatic descent speed for the cage",
    "MPC_TKO_SPEED": "takeoff climb speed for the cage",
    "MPC_TILTMAX_AIR": "tilt limit in position-controlled modes for the cage",
    "MPC_MAN_TILT_MAX": "tilt limit on the pilot's sticks for the cage",
}


def _parameters(profile: str) -> dict[str, int | float]:
    return load_baseline(profile, ROOT / BASELINE_DIRECTORY)


# --- Files ----------------------------------------------------------------------


def test_each_profile_has_one_standalone_parameter_file():
    directory = ROOT / BASELINE_DIRECTORY
    assert sorted(path.name for path in directory.iterdir()) == sorted(BASELINE_FILES.values())
    # Parameters live in data files, not in scripts that apply them.
    assert not list((ROOT / "deployment/px4").glob("*.nsh"))
    for name in BASELINE_FILES.values():
        rows = [
            line.split("\t")
            for line in (directory / name).read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")
        ]
        # QGroundControl's format: system 1, autopilot component 1.
        assert all(row[:2] == ["1", "1"] and row[4] in {"6", "9"} for row in rows), name


def _snapshots() -> list[Path]:
    return sorted((ROOT / SNAPSHOT_DIRECTORY).glob("*.params"))


@pytest.mark.parametrize("path", _snapshots(), ids=lambda path: path.name)
def test_every_snapshot_is_a_complete_sorted_parameter_record(path):
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# PX4 parameter snapshot: ")
    assert "\n# MAV ID\tCOMPONENT ID\tPARAM NAME\tVALUE\tTYPE\n" in text
    snapshot = parse_baseline(text)
    names = [line.split("\t")[2] for line in text.splitlines() if line and not line.startswith("#")]
    assert names == sorted(names)
    # A complete record: the flight controller's calibration and tuning too.
    assert len(snapshot) > 500
    assert any(name.startswith("CAL_") for name in snapshot)
    assert "MPC_THR_HOVER" in snapshot


def test_the_historical_snapshots_are_kept_whole():
    directory = ROOT / SNAPSHOT_DIRECTORY
    commissioned = parse_baseline(
        (directory / "real-commissioned-2026-09-04.params").read_text(encoding="utf-8")
    )
    assembly = parse_baseline((directory / "assembly-2026-10-09.params").read_text(encoding="utf-8"))
    assert (len(commissioned), len(assembly)) == (1155, 1152)


# --- Transport: the Pi endpoints and the ROS domain -------------------------------


@pytest.mark.parametrize(
    ("profile", "dds_port", "mavlink_port"),
    [
        ("hil", VARS["iii_hil_uxrce_dds_udp_port"], VARS["iii_hil_mavlink_udp_port"]),
        ("opti_track", VARS["iii_px4_uxrce_dds_udp_port"], VARS["iii_px4_mavlink_udp_port"]),
        ("real", VARS["iii_px4_uxrce_dds_udp_port"], VARS["iii_px4_mavlink_udp_port"]),
    ],
)
def test_px4_baseline_targets_the_provisioned_pi_endpoints(profile, dds_port, mavlink_port):
    parameters = _parameters(profile)
    assert parameters["UXRCE_DDS_CFG"] == 1000
    assert parameters["UXRCE_DDS_AG_IP"] == PI_ADDRESS
    assert parameters["UXRCE_DDS_PRT"] == dds_port
    assert parameters["MAV_2_CONFIG"] == 1000
    assert parameters["MAV_2_UDP_PRT"] == mavlink_port
    assert parameters["MAV_2_REMOTE_PRT"] == mavlink_port
    assert parameters["MAV_2_BROADCAST"] == 1
    # The aircraft baselines hold the telemetry radio on TELEM 1 at 57600 baud;
    # nothing else of MAVLink instances 0 and 1 is configured.
    radio = {key: value for key, value in parameters.items() if key.startswith(("MAV_0_", "MAV_1_"))}
    assert radio == ({} if profile == "hil" else {"MAV_0_CONFIG": 101})
    assert parameters.get("SER_TEL1_BAUD") == (None if profile == "hil" else 57600)


@pytest.mark.parametrize("profile", AIRCRAFT)
def test_aircraft_baselines_share_the_stack_domain_and_arrival_stamping(profile):
    parameters = _parameters(profile)
    # Contract C6: PX4's DDS domain equals the provisioned stack domain.
    assert parameters["UXRCE_DDS_DOM_ID"] == VARS["iii_ros_domain_id"]
    # Arrival stamping, as qualified in HIL.
    assert parameters["UXRCE_DDS_SYNCT"] == 0


# --- One aircraft: real and opti_track -------------------------------------------


def test_real_and_opti_track_are_the_same_aircraft():
    assert SAME_AIRCRAFT == {"real": "opti_track", "opti_track": "real"}
    real, opti_track = _parameters("real"), _parameters("opti_track")
    real_rows = baseline_rows((ROOT / BASELINE_DIRECTORY / "real.params").read_text(encoding="utf-8"))
    lab_rows = baseline_rows((ROOT / BASELINE_DIRECTORY / "opti_track.params").read_text(encoding="utf-8"))
    shared = set(real) & set(opti_track)
    # The list names only parameters both hold, so it cannot go stale silently.
    assert set(DIFFER_BY_DESIGN) <= shared
    for name in sorted(shared - set(DIFFER_BY_DESIGN)):
        # Airframe, motors, RC, arming, battery, hover thrust, transport: equal.
        assert real[name] == pytest.approx(opti_track[name], rel=1e-6), name
        assert real_rows[name].kind == lab_rows[name].kind, name


def test_real_baseline_undoes_everything_the_opti_track_baseline_changes():
    real, opti_track = _parameters("real"), _parameters("opti_track")
    assert set(opti_track) <= set(real)
    estimator_and_failsafes = {
        name: value for name, value in opti_track.items() if not name.startswith(TRANSPORT_PREFIXES)
    }
    changed = {name for name, value in estimator_and_failsafes.items() if real[name] != value}
    # The lab's estimator sources and failsafes all differ from the outdoor ones.
    assert {"EKF2_EV_CTRL", "EKF2_GPS_CTRL", "EKF2_HGT_REF", "SYS_HAS_GPS",
            "EKF2_NOAID_TOUT", "NAV_RCL_ACT", "COM_ARM_WO_GPS", "MPC_XY_VEL_MAX"} <= changed


# --- Estimators -----------------------------------------------------------------


def test_opti_track_baseline_is_vision_only():
    parameters = _parameters("opti_track")
    # Vision horizontal + vertical position + yaw; vision is the height
    # reference with the barometer as backup; no GPS or magnetometer.
    assert parameters["EKF2_EV_CTRL"] == 0b1011
    assert parameters["EKF2_HGT_REF"] == 3
    assert parameters["EKF2_BARO_CTRL"] == 1
    assert parameters["EKF2_GPS_CTRL"] == 0
    assert parameters["EKF2_MAG_TYPE"] == 5
    assert parameters["SYS_HAS_GPS"] == 0
    assert parameters["SYS_HAS_MAG"] == 0
    assert parameters["EKF2_NOAID_TOUT"] == 1_000_000
    # PX4's minimum for the vision yaw noise.
    assert parameters["EKF2_EVA_NOISE"] >= 0.05
    # EKF2_EV_DELAY is a float32 on PX4 (the measured latency, ms).
    assert isinstance(parameters["EKF2_EV_DELAY"], float)
    assert parameters["EKF2_EV_DELAY"] >= 0.0


def test_real_baseline_is_a_dual_rtk_gnss_aircraft():
    parameters = _parameters("real")
    # Two u-blox receivers on the GPS 1 and GPS 2 ports, as moving base and rover.
    assert (parameters["GPS_1_CONFIG"], parameters["GPS_2_CONFIG"]) == (201, 202)
    assert (parameters["GPS_1_PROTOCOL"], parameters["GPS_2_PROTOCOL"]) == (1, 1)
    assert parameters["GPS_UBX_MODE"] == 1
    # No blending: the EKF takes GPS 1, whose antenna EKF2_GPS_POS describes
    # (2026-12-07); GPS 2 only when GPS 1 times out.
    assert parameters["SENS_GPS_MASK"] == 0 and parameters["SENS_GPS_PRIME"] == 0
    # GNSS position, altitude, velocity and dual-antenna heading; the
    # magnetometer is neither fused nor required (its consistency check would
    # only block arming, 2026-12-04).
    assert parameters["SYS_HAS_GPS"] == 1 and parameters["SYS_HAS_MAG"] == 0
    assert parameters["EKF2_GPS_CTRL"] == 15
    assert parameters["EKF2_HGT_REF"] == 1
    assert parameters["EKF2_MAG_TYPE"] == 5
    # A critical battery lands; arming needs passing GNSS checks.
    assert parameters["COM_LOW_BAT_ACT"] == 2
    assert parameters["COM_ARM_WO_GPS"] == 0
    # No action on RC loss outdoors (decision of 2026-12-03).
    assert parameters["NAV_RCL_ACT"] == 0
    # No external vision outdoors.
    assert parameters["EKF2_EV_CTRL"] == 0


@pytest.mark.parametrize("profile", AIRCRAFT)
def test_site_measured_values_are_never_baselined(profile):
    parameters = _parameters(profile)
    # The geofence is set from the measured cage or the flight site.
    assert not any(key.startswith("GF_") for key in parameters)
    # Sensor calibration belongs to the individual flight controller.
    assert not any(key.startswith("CAL_") for key in parameters)


# --- Battery and failsafes ---------------------------------------------------------


@pytest.mark.parametrize("profile", AIRCRAFT)
def test_the_battery_comes_from_the_dronecan_power_module(profile):
    parameters = _parameters(profile)
    # BAT1 from the DroneCAN power module through PX4's own battery model
    # (UAVCAN_SUB_BAT 2); no I2C INA226 module is fitted.
    assert parameters["BAT1_SOURCE"] == 0
    assert parameters["UAVCAN_SUB_BAT"] == 2
    assert parameters["SENS_EN_INA226"] == 0
    assert parameters["UAVCAN_ENABLE"] != 0
    # A 6S pack; empty below full, and the warning levels in order.
    assert parameters["BAT1_N_CELLS"] == 6
    assert parameters["BAT1_V_EMPTY"] < parameters["BAT1_V_CHARGED"]
    assert 0 < parameters["BAT_EMERGEN_THR"] < parameters["BAT_CRIT_THR"] < parameters["BAT_LOW_THR"] < 1
    # A critical battery lands (Return would climb and fly home).
    assert parameters["COM_LOW_BAT_ACT"] == 2


# --- Motors, RC and the mode switch -------------------------------------------------


@pytest.mark.parametrize("profile", AIRCRAFT)
def test_each_motor_is_driven_by_exactly_one_main_output(profile):
    parameters = _parameters(profile)
    # MAIN 1-4 drive Motors 1-4 (functions 101-104), each exactly once. Which
    # output drives which motor follows the wiring: it is set and checked on
    # the flight controller (QGroundControl's actuator test) and adopted from
    # there.
    functions = [parameters[f"PWM_MAIN_FUNC{output}"] for output in range(1, 5)]
    assert sorted(functions) == [101, 102, 103, 104]
    others = {
        name: value for name, value in parameters.items()
        if name.startswith("PWM_MAIN_FUNC") and int(name[len("PWM_MAIN_FUNC"):]) > 4
    }
    assert not [name for name, value in others.items() if 101 <= value <= 112], others
    for output in range(1, 5):
        disarmed = parameters[f"PWM_MAIN_DIS{output}"]
        minimum = parameters[f"PWM_MAIN_MIN{output}"]
        maximum = parameters[f"PWM_MAIN_MAX{output}"]
        # Disarmed below the armed range, so a disarmed motor never spins.
        assert 800 <= disarmed < minimum < maximum <= 2200, output


@pytest.mark.parametrize("profile", AIRCRAFT)
def test_the_safety_pilots_transmitter_is_mapped_without_overlap(profile):
    parameters = _parameters(profile)
    assert parameters["COM_RC_IN_MODE"] == 0
    channels = [
        parameters[name] for name in
        ("RC_MAP_ROLL", "RC_MAP_PITCH", "RC_MAP_THROTTLE", "RC_MAP_YAW", "RC_MAP_KILL_SW", "RC_MAP_FLTMODE")
    ]
    # Every stick and switch mapped, each on its own channel.
    assert all(channel > 0 for channel in channels) and len(set(channels)) == len(channels)


# The mode switch's three positions: Position, Hold and PX4's Mission mode,
# which the selected mission's owned mode replaces.
MISSION_SWITCH = {"COM_FLTMODE1": 2, "COM_FLTMODE4": 4, "COM_FLTMODE6": 3}


@pytest.mark.parametrize("profile", AIRCRAFT)
def test_the_mode_switch_selects_position_hold_and_the_selected_mission(profile):
    parameters = _parameters(profile)
    for name, value in MISSION_SWITCH.items():
        assert parameters[name] == value, name


# --- Limits ---------------------------------------------------------------------------


@pytest.mark.parametrize("profile", AIRCRAFT)
def test_tilt_limits_leave_thrust_to_hold_altitude(profile):
    parameters = _parameters(profile)
    for name in ("MPC_TILTMAX_AIR", "MPC_MAN_TILT_MAX"):
        tilt = math.radians(parameters[name])
        # At the tilt limit the hover thrust must still hold the altitude.
        assert parameters["MPC_THR_HOVER"] / math.cos(tilt) < 1.0, name


# Share of a PX4 velocity limit the stack may command (Core
# flight_speed_limits.hpp, kPx4VelocityLimitMargin).
PX4_VELOCITY_MARGIN = 0.9
SPEED_CAP_HEADER = "src/III-Drone-Core/include/iii_drone_core/control/flight_speed_limits.hpp"
PROFILE_CAP_PREFIX = {"real": "kRealProfile", "opti_track": "kOptiTrackProfile"}


def _core_speed_caps(profile: str) -> dict[str, float]:
    import re

    header = (ROOT / SPEED_CAP_HEADER).read_text(encoding="utf-8")
    margin = float(re.search(r"kPx4VelocityLimitMargin\s*=\s*([0-9.]+);", header).group(1))
    assert margin == PX4_VELOCITY_MARGIN
    caps = {}
    for key, suffix in (("speed", "MaxSpeedCapMS"), ("up", "MaxUpCapMS"), ("down", "MaxDownCapMS")):
        name = PROFILE_CAP_PREFIX[profile] + suffix
        caps[key] = float(re.search(name + r"\s*=\s*([0-9.]+);", header).group(1))
    return caps


def _commanded_speed_limits() -> dict[str, float]:
    parameters = yaml.safe_load(
        (ROOT / "src/III-Drone-Configuration/config/parameter_sets/real/tracked/default.yaml")
        .read_text(encoding="utf-8")
    )["/**"]["ros__parameters"]
    prefix = "/control/trajectory_interpolator/interpolation_"
    return {
        "speed": parameters[prefix + "max_velocity_m_s"],
        "up": parameters[prefix + "max_up_velocity_m_s"],
        "down": parameters[prefix + "max_down_velocity_m_s"],
    }


PX4_SPEED_LIMIT = {"speed": "MPC_XY_VEL_MAX", "up": "MPC_Z_VEL_MAX_UP", "down": "MPC_Z_VEL_MAX_DN"}


@pytest.mark.parametrize("profile", AIRCRAFT)
def test_the_stack_never_commands_faster_than_the_profiles_px4_limits(profile):
    """real and opti_track fly the same `real` parameter set; Core caps it per
    runtime profile below 90 % of that profile's PX4 limits. The planned
    speed (a 3-D norm, which bounds the horizontal speed), climb and descent
    must stay within them, or PX4 clamps the reference and it runs ahead of
    the vehicle."""
    px4 = _parameters(profile)
    caps = _core_speed_caps(profile)
    commanded = _commanded_speed_limits()
    for key, px4_name in PX4_SPEED_LIMIT.items():
        # The cap is 90 % of the baseline: a baseline change must move it.
        assert caps[key] == pytest.approx(PX4_VELOCITY_MARGIN * px4[px4_name]), (profile, key)
        effective = min(commanded[key], caps[key])
        assert effective <= PX4_VELOCITY_MARGIN * px4[px4_name] + 1e-9, (profile, key)
    # PX4 limits its automatic modes to the maxima by itself; the baselines
    # must already agree.
    assert px4["MPC_XY_CRUISE"] <= px4["MPC_XY_VEL_MAX"]
    assert px4["MPC_VEL_MANUAL"] <= px4["MPC_XY_VEL_MAX"]
    assert px4["MPC_Z_V_AUTO_UP"] <= px4["MPC_Z_VEL_MAX_UP"]
    assert px4["MPC_Z_V_AUTO_DN"] <= px4["MPC_Z_VEL_MAX_DN"]


def test_the_field_parameters_fly_within_the_field_limits_without_a_cap():
    # Outdoors the tracked real values themselves are the commanded limits
    # (the accepted 2.1 m/s; 1.5 m/s up and 1.0 m/s down from 2026-12-09):
    # the real cap never has to cut them.
    px4 = _parameters("real")
    commanded = _commanded_speed_limits()
    for key, px4_name in PX4_SPEED_LIMIT.items():
        assert commanded[key] <= PX4_VELOCITY_MARGIN * px4[px4_name], key


def test_lab_speed_limits_are_stricter_than_the_field_limits():
    opti_track, real = _parameters("opti_track"), _parameters("real")
    for name in PX4_SPEED_LIMIT.values():
        assert opti_track[name] < real[name], name
    lab_caps, field_caps = _core_speed_caps("opti_track"), _core_speed_caps("real")
    for key in PX4_SPEED_LIMIT:
        assert lab_caps[key] < field_caps[key], key
    for name in ("MPC_TILTMAX_AIR", "MPC_MAN_TILT_MAX"):
        assert opti_track[name] < real[name], name
