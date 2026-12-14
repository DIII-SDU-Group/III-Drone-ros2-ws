import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from iii_drone_mcp.px4_command_client import Px4CommandClient


def test_mavsdk_server_port_defaults_to_standard_port():
    with patch.dict("os.environ", {}, clear=True):
        client = Px4CommandClient()

    assert client._server_port == 50051


def test_mavsdk_server_port_can_be_isolated_by_environment():
    with patch.dict("os.environ", {"III_MAVSDK_SERVER_PORT": "50081"}, clear=True):
        client = Px4CommandClient("udpin://0.0.0.0:14548")

    assert client._server_port == 50081


def test_mavsdk_server_uses_gcs_identity_by_default():
    with patch.dict("os.environ", {}, clear=True):
        client = Px4CommandClient()

    assert client._server_system_id == 255
    assert client._server_component_id == 190


def test_targeted_takeoff_uses_explicit_px4_identity():
    client = Px4CommandClient()
    plugin = MagicMock()
    plugin.send_message = AsyncMock()
    client._drone = MagicMock()
    client._drone.mavlink_direct = plugin

    with patch("mavsdk.mavlink_direct.MavlinkMessage") as message_type:
        result = asyncio.run(
            client.takeoff_target(
                target_system=8,
                target_component=1,
                takeoff_altitude_m=2.5,
                latitude_deg=55.47,
                longitude_deg=10.33,
                takeoff_altitude_amsl_m=17.5,
            )
        )

    assert result == {
        "command": "MAV_CMD_NAV_TAKEOFF",
        "target_system": 8,
        "target_component": 1,
        "takeoff_altitude_m": 2.5,
        "takeoff_altitude_amsl_m": 17.5,
        "latitude_deg": 55.47,
        "longitude_deg": 10.33,
    }
    assert message_type.call_args.kwargs["target_system_id"] == 8
    assert message_type.call_args.kwargs["target_component_id"] == 1
    assert '"command": 22' in message_type.call_args.kwargs["fields_json"]
    assert '"param5": 55.47' in message_type.call_args.kwargs["fields_json"]
    assert '"param7": 17.5' in message_type.call_args.kwargs["fields_json"]
    plugin.send_message.assert_awaited_once()


def test_targeted_land_uses_explicit_px4_identity():
    client = Px4CommandClient()
    plugin = MagicMock()
    plugin.send_message = AsyncMock()
    client._drone = MagicMock()
    client._drone.mavlink_direct = plugin

    with patch("mavsdk.mavlink_direct.MavlinkMessage") as message_type:
        result = asyncio.run(client.land_target(target_system=8, target_component=1))

    assert result == {
        "command": "MAV_CMD_NAV_LAND",
        "target_system": 8,
        "target_component": 1,
    }
    assert message_type.call_args.kwargs["target_system_id"] == 8
    assert message_type.call_args.kwargs["target_component_id"] == 1
    assert '"command": 21' in message_type.call_args.kwargs["fields_json"]
    plugin.send_message.assert_awaited_once()


def test_targeted_hold_uses_auto_loiter_on_explicit_px4_identity():
    client = Px4CommandClient()
    plugin = MagicMock()
    plugin.send_message = AsyncMock()
    client._drone = MagicMock()
    client._drone.mavlink_direct = plugin

    with patch("mavsdk.mavlink_direct.MavlinkMessage") as message_type:
        result = asyncio.run(client.hold_target(target_system=8, target_component=1))

    assert result["mode"] == "AUTO_LOITER"
    assert message_type.call_args.kwargs["target_system_id"] == 8
    assert '"command": 176' in message_type.call_args.kwargs["fields_json"]
    assert '"param3": 3' in message_type.call_args.kwargs["fields_json"]
    plugin.send_message.assert_awaited_once()


@pytest.mark.parametrize("value", ["0", "65536"])
def test_mavsdk_server_port_rejects_out_of_range_values(value):
    with patch.dict("os.environ", {"III_MAVSDK_SERVER_PORT": value}, clear=True):
        with pytest.raises(ValueError, match="III_MAVSDK_SERVER_PORT"):
            Px4CommandClient()


def test_the_shared_px4_link_is_detected_by_its_listening_port():
    import socket

    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        assert Px4CommandClient.shared_link_listening(server.getsockname()[1])
    assert not Px4CommandClient.shared_link_listening(1)


class _NoConnectionStateCore:
    async def connection_state(self):
        raise AssertionError("mavsdk_server never drops a connection-state subscription")
        yield  # pragma: no cover


class _HeartbeatTelemetry:
    def __init__(self):
        self.closed = []

    def _stream(self, name, value):
        async def stream():
            try:
                while True:
                    yield value
                    await asyncio.sleep(0)
            finally:
                self.closed.append(name)
        return stream()

    def armed(self):
        return self._stream("armed", True)

    def flight_mode(self):
        return self._stream("flight_mode", "HOLD")

    def in_air(self):
        return self._stream("in_air", False)


def test_a_step_waits_for_a_heartbeat_and_leaves_no_subscription_open():
    """One connection-state subscription per MCP step grew the shared link's
    callback queue for the server's lifetime: a step reads heartbeats instead
    and closes every stream it opened."""
    client = Px4CommandClient()
    telemetry = _HeartbeatTelemetry()
    client._drone = SimpleNamespace(core=_NoConnectionStateCore(), telemetry=telemetry)

    async def step():
        assert await client._wait_for_px4_heartbeat() is True
        return await client.telemetry_snapshot()

    snapshot = asyncio.run(step())
    assert (snapshot.armed, snapshot.flight_mode, snapshot.in_air) == (True, "HOLD", False)
    assert telemetry.closed == ["armed", "armed", "flight_mode", "in_air"]
