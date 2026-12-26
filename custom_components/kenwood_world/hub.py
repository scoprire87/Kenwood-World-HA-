"""Glue between the cloud APIs, the realtime channels and the entities.

Two backends share the same entity model:

* ``WorldHub``  – Kenwood World app (Drop Kitchen, MQTT events):
  Cooking Chef XL, kCook Multi Smart, CookEasy+.
* ``MeHub``     – Kenwood Me app (KitchenOS, WebSocket events):
  new generation appliances (e.g. Cooking Chef "Halo").
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import logging
from typing import Any

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_time_interval

from .api import (
    KenwoodWorldApi,
    KenwoodWorldAuthError,
    KenwoodWorldError,
    _mask_query,
)
from .const import (
    CONF_BASE_URL,
    CONF_MQTT_CLIENT_ID,
    CONF_REFRESH_TOKEN,
    CONNECTED_APPLIANCES,
    DEFAULT_BASE_URL,
    EVENTS_TYPE_WS,
    PLATFORM_ME,
    PLATFORM_WORLD,
    SIGNAL_APPLIANCE_UPDATE,
)
from .events import (
    HEATING,
    SETTING,
    SPEED,
    TEMPERATURE_SETPOINT,
    heating_from_setpoint,
    setting_to_speed,
    ApplianceState,
    ParsedEvent,
    parse_kos_message,
    parse_payload,
)
from .kos_api import KenwoodMeApi
from .mqtt_client import EventsListener

_LOGGER = logging.getLogger(__name__)

RECONNECT_DELAY = 60
# How often the event subscription of each appliance is renewed.
SUBSCRIBE_INTERVAL = timedelta(minutes=5)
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
    platform: str = PLATFORM_WORLD
    socket_type: str | None = None
    state: ApplianceState = field(default_factory=ApplianceState)

    @property
    def uid(self) -> str:
        """Unique id across both platforms."""
        return f"{self.platform}_{self.id}"


class BaseHub:
    """Shared state handling for both platforms."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.appliances: dict[str, Appliance] = {}
        self.connected = False
        self.last_unmatched_event: dict[str, Any] | None = None
        self._stopping = False
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._ws_task: asyncio.Task | None = None

    async def async_setup(self) -> None:
        """Authenticate, load appliances, start realtime updates."""
        raise NotImplementedError

    async def async_unload(self) -> None:
        """Stop everything."""
        self._stopping = True

    async def _ws_forever(
        self,
        connect_info: Callable[[], Awaitable[tuple[str, dict[str, str]]]],
        parse: Callable[[Any], list[ParsedEvent]],
        name: str,
    ) -> None:
        """Keep a WebSocket open, reconnecting with fresh credentials."""
        session = async_get_clientsession(self.hass)
        delay = 5
        while not self._stopping:
            try:
                url, headers = await connect_info()
                async with session.ws_connect(url, headers=headers, heartbeat=60) as ws:
                    self._ws = ws
                    _LOGGER.info("Connected to %s events", name)
                    self._set_connected(True)
                    delay = 5
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            _LOGGER.debug("%s WS: %s", name, msg.data[:2000])
                            self._apply_events(parse(msg.data), "websocket")
                        elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            break
            except asyncio.CancelledError:
                raise
            except KenwoodWorldAuthError as err:
                _LOGGER.error("%s authentication failed: %s", name, err)
                self._set_connected(False)
                self.entry.async_start_reauth(self.hass)
                return
            except (aiohttp.ClientError, KenwoodWorldError, asyncio.TimeoutError) as err:
                _LOGGER.warning("%s WebSocket error: %s", name, _mask_query(str(err)))
            finally:
                self._ws = None
            self._set_connected(False)
            if self._stopping:
                return
            await asyncio.sleep(delay)
            delay = min(delay * 2, 300)

    async def _stop_ws(self) -> None:
        if self._ws is not None and not self._ws.closed:
            await self._ws.close()
        if self._ws_task:
            self._ws_task.cancel()
            try:
                await self._ws_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._ws_task = None

    def _persist_refresh_token(self, token: str | None) -> None:
        if token and token != self.entry.data.get(CONF_REFRESH_TOKEN):
            self.hass.config_entries.async_update_entry(
                self.entry, data={**self.entry.data, CONF_REFRESH_TOKEN: token}
            )

    @callback
    def _set_connected(self, connected: bool) -> None:
        if connected == self.connected:
            return
        self.connected = connected
        for appliance in self.appliances.values():
            async_dispatcher_send(self.hass, SIGNAL_APPLIANCE_UPDATE.format(appliance.uid))

    @callback
    def _apply_events(self, events: list[ParsedEvent], source: str) -> None:
        touched: set[str] = set()
        for event in events:
            appliance = self._match(event.appliance_id)
            if appliance is None:
                self.last_unmatched_event = {"source": source, "raw": event.raw}
                _LOGGER.debug("Event for unknown appliance %s", event.appliance_id)
                continue
            appliance.state.apply(event)
            if event.type == TEMPERATURE_SETPOINT:
                heating = heating_from_setpoint(appliance.catalogue_id, event.value)
                if heating is not None:
                    appliance.state.values[HEATING] = heating
                    if not heating:
                        appliance.state.values[TEMPERATURE_SETPOINT] = 0
            if event.type == SETTING:
                speed = setting_to_speed(appliance.catalogue_id, event.value)
                if speed is not None:
                    appliance.state.values[SPEED] = speed
            touched.add(appliance.uid)
        for uid in touched:
            async_dispatcher_send(self.hass, SIGNAL_APPLIANCE_UPDATE.format(uid))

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


# ---------------------------------------------------------------------------
class WorldHub(BaseHub):
    """Kenwood World (Drop Kitchen) account."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, entry)
        self.api = KenwoodWorldApi(
            async_get_clientsession(hass),
            entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL),
            entry.data[CONF_REFRESH_TOKEN],
        )
        self._listener: EventsListener | None = None
        self._reconnect_unsub = None
        self._subscribe_unsub = None

    def _appliance_uri(self, appliance: Appliance) -> str:
        return appliance.raw.get("uri") or f"{self.api.user_uri}/appliances/{appliance.id}"

    async def _subscribe_all(self, *_: object, subscribe: bool = True) -> None:
        """Ask the cloud to stream every appliance's events, as the app does."""
        for appliance in list(self.appliances.values()):
            try:
                await self.api.subscribe_appliance(
                    self._appliance_uri(appliance), subscribe=subscribe
                )
            except KenwoodWorldError as err:
                _LOGGER.debug(
                    "%s of %s failed: %s",
                    "Subscription" if subscribe else "Unsubscription",
                    appliance.name,
                    err,
                )

    @callback
    def _set_connected(self, connected: bool) -> None:
        became_connected = connected and not self.connected
        super()._set_connected(connected)
        if became_connected:
            # Subscribe once the channel is open so no event is missed.
            self.entry.async_create_background_task(
                self.hass, self._subscribe_all(), "kenwood_world_subscribe"
            )

    async def async_setup(self) -> None:
        await self.api.refresh()
        self._persist_refresh_token(self.api.refresh_token)
        await self.api.get_user()
        await self._load_appliances()
        self._subscribe_unsub = async_track_time_interval(
            self.hass, self._subscribe_all, SUBSCRIBE_INTERVAL
        )
        if any(a.socket_type == EVENTS_TYPE_WS for a in self.appliances.values()):
            # The app opens a plain WebSocket for appliances with socket_type "ws".
            self._ws_task = self.entry.async_create_background_task(
                self.hass,
                self._ws_forever(self._ws_connect_info, parse_payload, "Kenwood World"),
                "kenwood_world_websocket",
            )
            return
        try:
            await self._start_listener()
        except KenwoodWorldAuthError:
            raise
        except KenwoodWorldError as err:
            _LOGGER.warning("Realtime events not available yet: %s", err)
            self._schedule_reconnect()

    async def _ws_connect_info(self) -> tuple[str, dict[str, str]]:
        await self.api.ensure_token()
        self._persist_refresh_token(self.api.refresh_token)
        url = await self.api.get_web_events_url(self.entry.data[CONF_MQTT_CLIENT_ID])
        return url, self.api.auth_header()

    async def async_unload(self) -> None:
        if self._subscribe_unsub:
            self._subscribe_unsub()
            self._subscribe_unsub = None
            try:
                async with asyncio.timeout(10):
                    await self._subscribe_all(subscribe=False)
            except Exception as err:  # noqa: BLE001 - best effort while unloading
                _LOGGER.debug("Unsubscribing appliances failed: %s", err)
        await super().async_unload()
        await self._stop_ws()
        if self._reconnect_unsub:
            self._reconnect_unsub()
            self._reconnect_unsub = None
        if self._listener:
            await self._listener.async_stop()
            self._listener = None

    async def _load_appliances(self) -> None:
        for item in await self.api.get_user_appliances():
            catalogue = item.get("appliance") or {}
            if isinstance(catalogue, dict):
                catalogue_id = catalogue.get("id")
                model = catalogue.get("name")
                kind = catalogue.get("type")
            else:  # may be just a URI or an id
                catalogue_id = str(catalogue).rstrip("/").rsplit("/", 1)[-1]
                model = kind = None
            socket_type = item.get("socket_type")
            if kind == "local":
                # Bluetooth-only devices (e.g. the kitchen scale) never reach the cloud.
                _LOGGER.debug("Skipping local appliance %s", model)
                continue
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
                socket_type=socket_type,
            )
        _LOGGER.debug(
            "Kenwood World appliances: %s",
            {k: (a.model, a.catalogue_id, a.socket_type) for k, a in self.appliances.items()},
        )

    async def _start_listener(self) -> None:
        client_id = self.entry.data[CONF_MQTT_CLIENT_ID]
        channel = await self.api.get_events_channel(client_id)
        self._persist_refresh_token(self.api.refresh_token)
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

    @callback
    def _handle_connection_change(self, connected: bool, rc: int) -> None:
        self._set_connected(connected)
        if not connected and rc in _AUTH_RC:
            # Broker credentials are short lived: ask the backend for new ones.
            self._schedule_reconnect()

    @callback
    def _handle_message(self, topic: str, payload: bytes) -> None:
        _LOGGER.debug("MQTT %s: %s", topic, payload[:2000])
        self._apply_events(parse_payload(payload), topic)


# ---------------------------------------------------------------------------
class MeHub(BaseHub):
    """Kenwood Me (KitchenOS) account."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, entry)
        self.api = KenwoodMeApi(async_get_clientsession(hass), entry.data[CONF_REFRESH_TOKEN])

    async def async_setup(self) -> None:
        await self.api.refresh()
        self._persist_refresh_token(self.api.refresh_token)
        await self.api.get_user()
        self._load_appliances()
        self._ws_task = self.entry.async_create_background_task(
            self.hass,
            self._ws_forever(self._ws_connect_info, parse_kos_message, "Kenwood Me"),
            "kenwood_me_websocket",
        )

    async def _ws_connect_info(self) -> tuple[str, dict[str, str]]:
        # The idToken in the URL expires: refresh before every (re)connection.
        self.api._expires_at = 0  # noqa: SLF001
        await self.api.ensure_token()
        self._persist_refresh_token(self.api.refresh_token)
        return self.api.websocket_url(), {}

    async def async_unload(self) -> None:
        await super().async_unload()
        await self._stop_ws()

    def _load_appliances(self) -> None:
        for device in self.api.devices():
            if not isinstance(device, dict) or not device.get("device_id"):
                continue
            appliance = device.get("appliance") or {}
            device_id = str(device["device_id"])
            model = appliance.get("name") or appliance.get("appliance_sku_id") or "Appliance"
            self.appliances[device_id] = Appliance(
                id=device_id,
                name=model,
                model=model,
                catalogue_id=appliance.get("appliance_sku_id") or appliance.get("id"),
                native_id=device_id,
                raw=device,
                platform=PLATFORM_ME,
            )
        _LOGGER.debug(
            "Kenwood Me appliances: %s",
            {k: a.model for k, a in self.appliances.items()},
        )
