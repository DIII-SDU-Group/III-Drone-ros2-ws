"""PX4 parameter baselines must match the Pi endpoints that provisioning creates."""

from __future__ import annotations

import ipaddress
from pathlib import Path
import sys

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/III-Drone-Contracts"))

from iii_drone_contracts.px4_parameters import (  # noqa: E402
    BASELINE_DIRECTORY,
    BASELINE_FILES,
    load_baseline,
)

VARS = yaml.safe_load(
    (ROOT / "deployment/ansible/vars/raspberry-pi-5-noble-arm64.yml").read_text(encoding="utf-8")
)
PI_ADDRESS = int(ipaddress.IPv4Interface(VARS["iii_px4_host_address"]).ip)
TRANSPORT_PREFIXES = ("UXRCE_DDS_", "MAV_2_")


def _parameters(profile: str) -> dict[str, int | float]:
    return load_baseline(profile, ROOT / BASELINE_DIRECTORY)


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


@pytest.mark.parametrize("profile", ["opti_track", "real"])
def test_aircraft_baselines_share_the_stack_domain_and_arrival_stamping(profile):
    parameters = _parameters(profile)
    # Contract C6: PX4's DDS domain equals the provisioned stack domain.
    assert parameters["UXRCE_DDS_DOM_ID"] == VARS["iii_ros_domain_id"]
    # Arrival stamping, as qualified in HIL.
    assert parameters["UXRCE_DDS_SYNCT"] == 0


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
    assert parameters["EKF2_EVA_NOISE"] >= 0.05
    # EKF2_EV_DELAY is a float32 on PX4, measured from the 2026-11-02 flight.
    assert isinstance(parameters["EKF2_EV_DELAY"], float)
    assert parameters["EKF2_EV_DELAY"] == 15.0
    # The airframe's measured hover thrust, held by both baselines.
    assert parameters["MPC_THR_HOVER"] == pytest.approx(0.80)
    assert _parameters("real")["MPC_THR_HOVER"] == parameters["MPC_THR_HOVER"]


@pytest.mark.parametrize("profile", ["opti_track", "real"])
def test_site_measured_values_are_never_baselined(profile):
    parameters = _parameters(profile)
    # The geofence is set from the measured cage or the flight site.
    assert not any(key.startswith("GF_") for key in parameters)
    # Sensor calibration belongs to the individual flight controller.
    assert not any(key.startswith("CAL_") for key in parameters)


def test_real_baseline_is_a_dual_rtk_gnss_aircraft():
    parameters = _parameters("real")
    # Two u-blox receivers on the GPS 1 and GPS 2 ports, as moving base and rover.
    assert (parameters["GPS_1_CONFIG"], parameters["GPS_2_CONFIG"]) == (201, 202)
    assert (parameters["GPS_1_PROTOCOL"], parameters["GPS_2_PROTOCOL"]) == (1, 1)
    assert parameters["GPS_UBX_MODE"] == 1
    assert parameters["SENS_GPS_MASK"] == 7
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
    # No external vision outdoors.
    assert parameters["EKF2_EV_CTRL"] == 0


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


SNAPSHOT = ROOT / "deployment/px4/snapshots/real-commissioned-2026-09-04.params"
ASSEMBLY_SNAPSHOT = ROOT / "deployment/px4/snapshots/assembly-2026-10-09.params"
# Set on 2026-10-09: the GNSS heading, the motor outputs, the RC transmitter,
# no failure injection, and the outdoor review (no magnetometer fusion, Land on
# a critical battery, GNSS checks before arming, lower speed limits).
SET_DURING_ASSEMBLY = {
    "EKF2_MAG_TYPE", "COM_LOW_BAT_ACT", "COM_ARM_WO_GPS", "MPC_XY_VEL_MAX", "MPC_VEL_MANUAL",
    "MPC_Z_VEL_MAX_UP", "MPC_Z_V_AUTO_UP",
    "EKF2_GPS_CTRL", "COM_RC_IN_MODE", "SYS_FAILURE_EN", "RC_MAP_ROLL", "RC_MAP_PITCH",
    "RC_MAP_THROTTLE", "RC_MAP_YAW", "RC_MAP_KILL_SW", "RC_MAP_FLTMODE", "COM_FLTMODE1",
    "COM_FLTMODE4", "COM_FLTMODE6",
} | {f"PWM_MAIN_{kind}{output}" for kind in ("FUNC", "MIN", "MAX") for output in range(1, 5)}


def test_the_commissioned_flight_controller_is_tracked_in_full():
    from iii_drone_contracts.px4_parameters import parse_baseline

    snapshot = parse_baseline(SNAPSHOT.read_text(encoding="utf-8"))
    assert len(snapshot) == 1155
    # A reference record: complete, with this airframe's calibration.
    assert any(name.startswith("CAL_") for name in snapshot)
    assert "MPC_THR_HOVER" in snapshot


def test_real_baseline_takes_its_values_from_the_commissioned_snapshot():
    from iii_drone_contracts.px4_parameters import parse_baseline

    snapshot = parse_baseline(SNAPSHOT.read_text(encoding="utf-8"))
    for name, value in _parameters("real").items():
        if (name.startswith(TRANSPORT_PREFIXES) or name in SET_DURING_ASSEMBLY
                or name in MEASURED_AFTER_ASSEMBLY or name in BATTERY_AFTER_ASSEMBLY
                or name in TILT_AFTER_ASSEMBLY or name in SET_IN_THE_FIELD):
            # The transport moved to Ethernet after the snapshot.
            continue
        assert name in snapshot, name
        assert snapshot[name] == pytest.approx(value, rel=1e-6), name
        assert type(snapshot[name]) is type(value), name


# The transmitter calibration of 2026-10-29 put throttle on channel 2 and pitch
# on channel 3 (the assembly snapshot has them the other way round).
RECALIBRATED_AFTER_ASSEMBLY = {"RC_MAP_PITCH": 3, "RC_MAP_THROTTLE": 2}
# Measured in the steady hovers of 2026-12-01 to 2026-12-03.
MEASURED_AFTER_ASSEMBLY = {"MPC_THR_HOVER": 0.80}
# The mode switch's third position: PX4's Mission mode, which the selected
# mission's owned mode replaces (2026-12-01; assembly had External Mode 1).
MISSION_SWITCH = {"COM_FLTMODE1": 2, "COM_FLTMODE4": 4, "COM_FLTMODE6": 3}


def test_the_mode_switch_selects_position_hold_and_the_selected_mission():
    for profile in ("real", "opti_track"):
        parameters = _parameters(profile)
        for name, value in MISSION_SWITCH.items():
            assert parameters[name] == value, (profile, name)


# Motor outputs reassigned on the flight controller on 2026-12-01.
REWIRED_AFTER_ASSEMBLY = {
    "PWM_MAIN_FUNC1": 104,
    "PWM_MAIN_FUNC2": 102,
    "PWM_MAIN_FUNC3": 101,
    "PWM_MAIN_FUNC4": 103,
}


# The battery is read from the DroneCAN power module, not an I2C INA226 module
# (2026-12-03; both snapshots subscribe to no battery and enable the INA226).
# UAVCAN_SUB_BAT 2: PX4's own battery model filters the module's voltage and
# current, because the module's charge follows the loaded voltage.
# BAT1_V_CHARGED 4.2 (2026-12-04): the pack's real full cell voltage; PX4's
# default 4.05 showed 95 % at 24.16 V. BAT1_CAPACITY: the 7000 mAh pack, so PX4
# counts the module's current.
BATTERY_AFTER_ASSEMBLY = {
    "UAVCAN_SUB_BAT": 2, "SENS_EN_INA226": 0, "BAT1_V_CHARGED": 4.2, "BAT1_CAPACITY": 7000.0,
}


# Tilt limits lowered from the commissioned 45/35 degrees (2026-12-03): at a
# hover thrust of 0.80 the aircraft holds its altitude only up to about 37.
TILT_AFTER_ASSEMBLY = {"MPC_TILTMAX_AIR": 30.0, "MPC_MAN_TILT_MAX": 25.0}
# Set on the first field day (2026-12-04): no magnetometer required, the
# heading is the dual-antenna GNSS heading; the motors' maximum PWM raised
# from 1900 to 1980 us.
SET_IN_THE_FIELD = {
    "SYS_HAS_MAG": 0,
    "PWM_MAIN_MAX1": 1980, "PWM_MAIN_MAX2": 1980, "PWM_MAIN_MAX3": 1980, "PWM_MAIN_MAX4": 1980,
}


def test_real_tilt_limits_leave_thrust_to_hold_altitude():
    import math

    real = _parameters("real")
    for name, value in TILT_AFTER_ASSEMBLY.items():
        assert real[name] == value, name
        assert real["MPC_THR_HOVER"] / math.cos(math.radians(value)) < 1.0, name


def test_the_battery_comes_from_the_dronecan_power_module():
    for profile in ("real", "opti_track"):
        parameters = _parameters(profile)
        for name, value in BATTERY_AFTER_ASSEMBLY.items():
            assert parameters[name] == value, (profile, name)


def test_the_motor_outputs_follow_the_latest_assignment():
    for profile in ("real", "opti_track"):
        parameters = _parameters(profile)
        for name, value in REWIRED_AFTER_ASSEMBLY.items():
            assert parameters[name] == value, (profile, name)


def test_the_rc_transmitter_mapping_follows_the_latest_calibration():
    for profile in ("real", "opti_track"):
        parameters = _parameters(profile)
        for name, value in RECALIBRATED_AFTER_ASSEMBLY.items():
            assert parameters[name] == value, (profile, name)


def test_the_assembled_flight_controller_is_tracked_in_full_with_the_real_baseline():
    from iii_drone_contracts.px4_parameters import parse_baseline

    snapshot = parse_baseline(ASSEMBLY_SNAPSHOT.read_text(encoding="utf-8"))
    assert len(snapshot) == 1152
    for name, value in _parameters("real").items():
        if (
            name in RECALIBRATED_AFTER_ASSEMBLY
            or name in MEASURED_AFTER_ASSEMBLY
            or name in REWIRED_AFTER_ASSEMBLY
            or name in MISSION_SWITCH
            or name in BATTERY_AFTER_ASSEMBLY
            or name in TILT_AFTER_ASSEMBLY
            or name in SET_IN_THE_FIELD
        ):
            continue
        assert snapshot[name] == pytest.approx(value, rel=1e-6), name
        assert type(snapshot[name]) is type(value), name
    # The motor outputs and the RC transmitter set up during assembly.
    assert [snapshot[f"PWM_MAIN_FUNC{n}"] for n in range(1, 5)] == [102, 103, 104, 101]
    assert snapshot["COM_RC_IN_MODE"] == 0


def test_opti_track_speed_limits_are_above_the_commanded_speed():
    configuration = yaml.safe_load(
        (ROOT / "src/III-Drone-Configuration/config/parameter_sets/real/tracked/default.yaml")
        .read_text(encoding="utf-8")
    )
    text = yaml.safe_dump(configuration)
    commanded = float(
        text.split("/control/trajectory_interpolator/interpolation_max_velocity_m_s:")[1].split()[0]
    )
    opti_track, real = _parameters("opti_track"), _parameters("real")
    limits = ("MPC_XY_VEL_MAX", "MPC_Z_VEL_MAX_UP", "MPC_Z_VEL_MAX_DN")
    for name in limits:
        # Looser than the stack's fastest reference, tighter than outdoors.
        assert 2 * commanded <= opti_track[name] <= real[name], name
    for name in ("MPC_TILTMAX_AIR", "MPC_MAN_TILT_MAX"):
        assert opti_track[name] < real[name], name
    # PX4 lowers these to the maxima by itself; the baseline must already agree.
    assert opti_track["MPC_XY_CRUISE"] <= opti_track["MPC_XY_VEL_MAX"]
    assert opti_track["MPC_VEL_MANUAL"] <= opti_track["MPC_XY_VEL_MAX"]
    assert opti_track["MPC_Z_V_AUTO_UP"] <= opti_track["MPC_Z_VEL_MAX_UP"]
    assert opti_track["MPC_Z_V_AUTO_DN"] <= opti_track["MPC_Z_VEL_MAX_DN"]
