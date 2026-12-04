"""Glue between the cloud API, the MQTT listener and the entities."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later

from .api import KenwoodWorldApi, KenwoodWorldAuthError, KenwoodWorldError
from .const import (
    CONF_BASE_URL,
    CONF_MQTT_CLIENT_ID,
    CONF_REFRESH_TOKEN,
    CONNECTED_APPLIANCES,
    DEFAULT_BASE_URL,
    SIGNAL_APPLIANCE_UPDATE,
)
from .events import ApplianceState, parse_payload
from .mqtt_client import EventsListener

_LOGGER = logging.getLogger(__name__)

RECONNECT_DELAY = 60
# paho return codes meaning "bad credentials" / "not authorised"
_AUTH_RC = (4, 5)


@dataclass
class Appliance:
    """A paired appliance."""

    id: str
    name: str
    model: str
    catalogue_id: str | None
    native_id: str | None
    raw: dict[str, Any]
    state: ApplianceState = field(default_factory=ApplianceState)


class KenwoodWorldHub:
    """Holds the API session, the appliances and their live state."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.api = KenwoodWorldApi(
            async_get_clientsession(hass),
            entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL),
            entry.data[CONF_REFRESH_TOKEN],
        )
        self.appliances: dict[str, Appliance] = {}
        self.mqtt_connected = False
        self.last_unmatched_event: dict[str, Any] | None = None
        self._listener: EventsListener | None = None
        self._reconnect_unsub = None
        self._stopping = False

    async def async_setup(self) -> None:
        """Authenticate, load appliances and start the realtime listener."""
        await self.api.refresh()
        self._persist_refresh_token()
        await self.api.get_user()
        await self._load_appliances()
        try:
            await self._start_listener()
        except KenwoodWorldAuthError:
            raise
        except KenwoodWorldError as err:
            _LOGGER.warning("Realtime events not available yet: %s", err)
            self._schedule_reconnect()

    async def async_unload(self) -> None:
        """Stop everything."""
        self._stopping = True
        if self._reconnect_unsub:
            self._reconnect_unsub()
            self._reconnect_unsub = None
        if self._listener:
            await self._listener.async_stop()
            self._listener = None

    # ---------------------------------------------------------------- helpers
    def _persist_refresh_token(self) -> None:
        token = self.api.refresh_token
        if token and token != self.entry.data.get(CONF_REFRESH_TOKEN):
            self.hass.config_entries.async_update_entry(
                self.entry, data={**self.entry.data, CONF_REFRESH_TOKEN: token}
            )

    async def _load_appliances(self) -> None:
        for item in await self.api.get_user_appliances():
            catalogue = item.get("appliance") or {}
            if isinstance(catalogue, dict):
                catalogue_id = catalogue.get("id")
                model = catalogue.get("name")
            else:  # may be just a URI or an id
                catalogue_id = str(catalogue).rstrip("/").rsplit("/", 1)[-1]
                model = None
            catalogue_id = str(catalogue_id) if catalogue_id is not None else None
            model = model or CONNECTED_APPLIANCES.get(catalogue_id or "", "Appliance")
            appliance_id = str(item.get("id"))
            self.appliances[appliance_id] = Appliance(
                id=appliance_id,
                name=item.get("alias") or model,
                model=model,
                catalogue_id=catalogue_id,
                native_id=item.get("native_id"),
                raw=item,
            )
        _LOGGER.debug(
            "Appliances: %s",
            {k: (a.model, a.catalogue_id) for k, a in self.appliances.items()},
        )

    async def _start_listener(self) -> None:
        client_id = self.entry.data[CONF_MQTT_CLIENT_ID]
        channel = await self.api.get_events_channel(client_id)
        self._persist_refresh_token()
        self._listener = EventsListener(
            self.hass.loop,
            channel,
            client_id,
            self._handle_message,
            self._handle_connection_change,
        )
        await self._listener.async_start()

    def _schedule_reconnect(self) -> None:
        if self._stopping or self._reconnect_unsub:
            return

        async def _reconnect(_now) -> None:  # noqa: ANN001
            self._reconnect_unsub = None
            if self._listener:
                await self._listener.async_stop()
                self._listener = None
            try:
                await self._start_listener()
            except KenwoodWorldError as err:
                _LOGGER.warning("Reconnect failed: %s", err)
                self._schedule_reconnect()

        self._reconnect_unsub = async_call_later(self.hass, RECONNECT_DELAY, _reconnect)

    # -------------------------------------------------------------- callbacks
    @callback
    def _handle_connection_change(self, connected: bool, rc: int) -> None:
        self.mqtt_connected = connected
        for appliance_id in self.appliances:
            async_dispatcher_send(self.hass, SIGNAL_APPLIANCE_UPDATE.format(appliance_id))
        if not connected and rc in _AUTH_RC:
            # Broker credentials are short lived: ask the backend for new ones.
            self._schedule_reconnect()

    @callback
    def _handle_message(self, topic: str, payload: bytes) -> None:
        _LOGGER.debug("MQTT %s: %s", topic, payload[:2000])
        for event in parse_payload(payload):
            appliance = self._match(event.appliance_id)
            if appliance is None:
                self.last_unmatched_event = {"topic": topic, "raw": event.raw}
                _LOGGER.debug("Event for unknown appliance %s", event.appliance_id)
                continue
            appliance.state.apply(event)
            async_dispatcher_send(self.hass, SIGNAL_APPLIANCE_UPDATE.format(appliance.id))

    def _match(self, appliance_id: str | None) -> Appliance | None:
        if appliance_id is not None:
            if appliance_id in self.appliances:
                return self.appliances[appliance_id]
            for appliance in self.appliances.values():
                if appliance_id in (appliance.native_id, appliance.raw.get("uri")):
                    return appliance
        if len(self.appliances) == 1:
            return next(iter(self.appliances.values()))
        return None
