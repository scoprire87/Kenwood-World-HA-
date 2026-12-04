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
    assert result["type"] is FlowResultType.FORM

    with patch(
        "custom_components.kenwood_world.api.KenwoodWorldApi.login", fake_login
    ), patch("custom_components.kenwood_world.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"email": "a@b.c", "password": "x"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["refresh_token"] == "rt"
    assert result["data"]["user_id"] == 27059


async def test_config_flow_invalid_auth(hass: HomeAssistant) -> None:
    """Bad credentials show an error."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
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
        unique_id="27059",
        data={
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
        f"{api}.get_events_channel", AsyncMock(return_value=CHANNEL)
    ), patch("custom_components.kenwood_world.hub.EventsListener", FakeListener):
        # get_user is mocked, so set the user the real method would store
        with patch(f"{api}.user_uri", "/api/v1/users/27059"):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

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

    assert await hass.config_entries.async_unload(entry.entry_id)
