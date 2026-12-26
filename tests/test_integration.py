"""Home Assistant tests (need pytest-homeassistant-custom-component)."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant import config_entries  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.data_entry_flow import FlowResultType  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

from custom_components.kenwood_world.api import (  # noqa: E402
    KenwoodWorldAuthError,
    MqttChannel,
)
from custom_components.kenwood_world.const import DOMAIN  # noqa: E402

USER = {"id": 27059, "uri": "/api/v1/users/27059", "email": "a@b.c"}
APPLIANCES = [{"id": 7, "alias": "Il mio Chef", "appliance": {"id": 209, "name": "Cooking Chef XL"}}]
CHANNEL = MqttChannel.from_json(
    {
        "connection": {"host": "mqtt.example", "port": 443, "scheme": "wss", "client_id": "c"},
        "events": {"topic": "users/27059/events"},
    }
)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable custom integrations."""
    yield


async def test_config_flow(hass: HomeAssistant) -> None:
    """Login creates an entry."""

    async def fake_login(self, email, password):
        self.refresh_token = "rt"
        self.user = USER
        return {"access_token": "at"}

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "world"}
    )
    assert result["type"] is FlowResultType.FORM

    with patch(
        "custom_components.kenwood_world.api.KenwoodWorldApi.login", fake_login
    ), patch("custom_components.kenwood_world.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"email": "a@b.c", "password": "x"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["refresh_token"] == "rt"
    assert result["data"]["user_id"] == "27059"
    assert result["data"]["platform"] == "world"


async def test_config_flow_invalid_auth(hass: HomeAssistant) -> None:
    """Bad credentials show an error."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "world"}
    )
    with patch(
        "custom_components.kenwood_world.api.KenwoodWorldApi.login",
        side_effect=KenwoodWorldAuthError("bad"),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"email": "a@b.c", "password": "x"}
        )
    assert result["errors"] == {"base": "invalid_auth"}


async def test_setup_and_push(hass: HomeAssistant) -> None:
    """Entities are created and updated by MQTT messages."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="world_27059",
        data={
            "platform": "world",
            "email": "a@b.c",
            "base_url": "https://api.getdrop.io/",
            "user_id": 27059,
            "refresh_token": "rt",
            "mqtt_client_id": "cid",
        },
    )
    entry.add_to_hass(hass)

    captured = {}

    class FakeListener:
        def __init__(self, loop, channel, client_id, on_message, on_conn):
            captured["on_message"] = on_message
            captured["on_conn"] = on_conn

        async def async_start(self):
            captured["on_conn"](True, 0)

        async def async_stop(self):
            pass

    api = "custom_components.kenwood_world.api.KenwoodWorldApi"
    with patch(f"{api}.refresh", AsyncMock(return_value={})), patch(
        f"{api}.get_user", AsyncMock(return_value=USER)
    ), patch(f"{api}.get_user_appliances", AsyncMock(return_value=APPLIANCES)), patch(
        f"{api}.subscribe_appliance", AsyncMock()
    ) as subscribe, patch(
        f"{api}.get_events_channel", AsyncMock(return_value=CHANNEL)
    ), patch("custom_components.kenwood_world.hub.EventsListener", FakeListener):
        # get_user is mocked, so set the user the real method would store
        with patch(f"{api}.user_uri", "/api/v1/users/27059"):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

    subscribe.assert_awaited_with("/api/v1/users/27059/appliances/7", subscribe=True)
    state = hass.states.get("sensor.il_mio_chef_temperature")
    assert state is not None, sorted(hass.states.async_entity_ids())
    assert state.state == "unknown"

    captured["on_message"](
        "users/27059/events",
        json.dumps(
            [
                {"appliance_id": 7, "event": {"type": "Temperature", "value": {"value": 85, "unit": "c"}}},
                {"appliance_id": 7, "event": {"type": "Status", "value": "running"}},
                {"appliance_id": 7, "event": {"type": "RemainingTime", "value": 600}},
            ]
        ).encode(),
    )
    await hass.async_block_till_done()

    assert hass.states.get("sensor.il_mio_chef_temperature").state == "85"
    assert hass.states.get("sensor.il_mio_chef_status").state == "running"
    assert hass.states.get("binary_sensor.il_mio_chef_running").state == "on"
    assert float(hass.states.get("sensor.il_mio_chef_remaining_time").state) == 10

    with patch(f"{api}.subscribe_appliance", AsyncMock()) as unsubscribe, patch(
        f"{api}.user_uri", "/api/v1/users/27059"
    ):
        assert await hass.config_entries.async_unload(entry.entry_id)
    unsubscribe.assert_awaited_with("/api/v1/users/27059/appliances/7", subscribe=False)


KOS_USER = {
    "user_id": "u-1",
    "email": "a@b.c",
    "devices": [
        {"device_id": "dev-1", "appliance": {"id": "a1", "name": "Cooking Chef", "appliance_sku_id": "cckg:Halo"}}
    ],
}


async def test_config_flow_me(hass: HomeAssistant) -> None:
    """Kenwood Me login creates an entry."""

    async def fake_login(self, email, password):
        self.refresh_token = "kos-rt"
        self.id_token = "id"
        return {}

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "me"}
    )
    api = "custom_components.kenwood_world.kos_api.KenwoodMeApi"
    with patch(f"{api}.login", fake_login), patch(
        f"{api}.get_user", AsyncMock(return_value=KOS_USER)
    ), patch("custom_components.kenwood_world.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"email": "a@b.c", "password": "x"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["platform"] == "me"
    assert result["data"]["refresh_token"] == "kos-rt"
    assert result["result"].unique_id == "me_u-1"


async def test_setup_me_and_push(hass: HomeAssistant) -> None:
    """Kenwood Me devices become entities fed by WebSocket messages."""
    from custom_components.kenwood_world.events import parse_kos_message
    from custom_components.kenwood_world.hub import MeHub

    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="me_u-1",
        data={"platform": "me", "email": "a@b.c", "user_id": "u-1", "refresh_token": "rt"},
    )
    entry.add_to_hass(hass)

    async def fake_get_user(self):
        self.user = KOS_USER
        return KOS_USER

    async def fake_loop(self, *args):
        self._set_connected(True)

    api = "custom_components.kenwood_world.kos_api.KenwoodMeApi"
    with patch(f"{api}.refresh", AsyncMock(return_value={})), patch(
        f"{api}.get_user", fake_get_user
    ), patch.object(MeHub, "_ws_forever", fake_loop):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    hub = entry.runtime_data
    assert hub.connected
    hub._apply_events(
        parse_kos_message(
            json.dumps(
                {
                    "type": "device_state_event",
                    "device_id": "dev-1",
                    "state": "kitchenos:DeviceState:Running",
                    "capability": {
                        "reference_capability_id": "kitchenos:Capability:Cook",
                        "settings": [
                            {
                                "reference_setting_id": "kitchenos:Setting:Temperature",
                                "value": {"type": "numeric", "amount": 100, "reference_unit_id": "kitchenos:Unit:Celsius"},
                            },
                            {
                                "reference_setting_id": "kitchenos:Setting:Speed",
                                "value": {"type": "nominal", "reference_value_id": "kitchenos:Value:Stir"},
                            },
                        ],
                        "state": {
                            "id": "kitchenos:CapabilityState:Heating",
                            "name": "Cottura",
                            "progress": {"type": "timed", "timer": "remaining", "duration": 900, "time_remaining": "PT5M"},
                        },
                    },
                }
            )
        ),
        "websocket",
    )
    await hass.async_block_till_done()

    assert hass.states.get("sensor.cooking_chef_status").state == "running"
    assert hass.states.get("sensor.cooking_chef_target_temperature").state == "100"
    assert float(hass.states.get("sensor.cooking_chef_remaining_time").state) == 5
    assert hass.states.get("sensor.cooking_chef_speed").state == "stir"
    assert hass.states.get("sensor.cooking_chef_program").state == "Cottura"
    assert hass.states.get("binary_sensor.cooking_chef_heating").state == "on"

    assert await hass.config_entries.async_unload(entry.entry_id)


# Shape of the real GET {user_uri}/appliances response (ids anonymised).
REAL_APPLIANCES = [
    {
        "id": "01a24253-0000-0000-0000-000000000001",
        "uri": "/api/v1/users/1/appliances/01a24253-0000-0000-0000-000000000001",
        "native_id": "AABBCCDDEEFF",
        "appliance": {"id": 168, "name": "kCook Multi", "category": "Robot", "type": "smart"},
        "claim_type": "P",
        "alias": None,
        "socket_type": "ws",
    },
    {
        "id": "01923d40-0000-0000-0000-000000000002",
        "native_id": "112233445566",
        "appliance": {"id": 209, "name": "Cooking Chef XL", "category": "Standmixer", "type": "smart"},
        "alias": None,
        "socket_type": "ws",
    },
    {
        "id": "017c3cce-0000-0000-0000-000000000003",
        "native_id": "665544332211",
        "appliance": {"id": 172, "name": "Scale", "category": "Scale", "type": "local"},
        "alias": None,
        "socket_type": None,
    },
]


async def test_world_ws_appliances(hass: HomeAssistant) -> None:
    """Appliances with socket_type ws use the WebSocket channel; the scale is skipped."""
    from custom_components.kenwood_world.hub import WorldHub

    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="world_1",
        data={
            "platform": "world",
            "email": "a@b.c",
            "base_url": "https://api.getdrop.io/",
            "user_id": "1",
            "refresh_token": "rt",
            "mqtt_client_id": "cid",
        },
    )
    entry.add_to_hass(hass)
    started = {}

    async def fake_ws(self, connect_info, parse, name):
        started["name"] = name
        self._set_connected(True)

    api = "custom_components.kenwood_world.api.KenwoodWorldApi"
    with patch(f"{api}.refresh", AsyncMock(return_value={})), patch(
        f"{api}.get_user", AsyncMock(return_value=USER)
    ), patch(f"{api}.user_uri", "/api/v1/users/1"), patch(
        f"{api}.get_user_appliances", AsyncMock(return_value=REAL_APPLIANCES)
    ), patch(f"{api}.subscribe_appliance", AsyncMock()) as subscribe, patch.object(
        WorldHub, "_ws_forever", fake_ws
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    hub = entry.runtime_data
    assert started["name"] == "Kenwood World"
    subscribed = sorted(call.args[0] for call in subscribe.await_args_list)
    assert subscribed == [
        "/api/v1/users/1/appliances/01923d40-0000-0000-0000-000000000002",
        "/api/v1/users/1/appliances/01a24253-0000-0000-0000-000000000001",
    ]
    assert sorted(a.model for a in hub.appliances.values()) == ["Cooking Chef XL", "kCook Multi"]
    assert hass.states.get("sensor.kcook_multi_status") is not None
    assert hass.states.get("sensor.cooking_chef_xl_status") is not None

    from custom_components.kenwood_world.events import parse_payload

    hub._apply_events(
        parse_payload(
            b'{"appliance_id":"01a24253-0000-0000-0000-000000000001",'
            b'"event":{"type":"Setting","value":483,"timestamp":1}}'
        ),
        "websocket",
    )
    await hass.async_block_till_done()
    assert hass.states.get("sensor.kcook_multi_speed").state == "2"

    def setpoint(value):
        return parse_payload(
            b'{"appliance_id":"01a24253-0000-0000-0000-000000000001",'
            b'"event":{"type":"TemperatureSetpoint","value":%d,"timestamp":2}}' % value
        )

    hub._apply_events(setpoint(29), "websocket")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.kcook_multi_target_temperature").state == "0"
    assert hass.states.get("binary_sensor.kcook_multi_heating").state == "off"
    hub._apply_events(setpoint(60), "websocket")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.kcook_multi_target_temperature").state == "60"
    assert hass.states.get("binary_sensor.kcook_multi_heating").state == "on"
    with patch(f"{api}.subscribe_appliance", AsyncMock()):
        assert await hass.config_entries.async_unload(entry.entry_id)
