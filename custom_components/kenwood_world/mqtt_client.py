"""MQTT (over WebSocket or TLS) listener for appliance events.

The app uses HiveMQ with WebSocket path ``/mqtt`` when the scheme is WSS and
plain MQTT over TLS when the scheme is MQTTS. paho-mqtt runs its own network
thread; callbacks are handed back to the Home Assistant event loop.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
import ssl

import paho.mqtt.client as mqtt

from .api import MqttChannel

_LOGGER = logging.getLogger(__name__)


class EventsListener:
    """Wraps a paho client subscribed to the user's events topic."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        channel: MqttChannel,
        fallback_client_id: str,
        on_message: Callable[[str, bytes], None],
        on_connection_change: Callable[[bool, int], None],
    ) -> None:
        self._loop = loop
        self._channel = channel
        self._on_message = on_message
        self._on_connection_change = on_connection_change
        client_id = channel.client_id or fallback_client_id
        transport = "websockets" if channel.scheme == "WSS" else "tcp"

        kwargs = {"client_id": client_id, "transport": transport}
        if hasattr(mqtt, "CallbackAPIVersion"):  # paho-mqtt >= 2.0
            kwargs["callback_api_version"] = mqtt.CallbackAPIVersion.VERSION1
        self._client = mqtt.Client(**kwargs)
        if transport == "websockets":
            self._client.ws_set_options(path="/mqtt")
        if channel.username:
            self._client.username_pw_set(channel.username, channel.password)
        self._client.reconnect_delay_set(min_delay=5, max_delay=300)
        self._client.on_connect = self._handle_connect
        self._client.on_disconnect = self._handle_disconnect
        self._client.on_message = self._handle_message
        if hasattr(self._client, "on_connect_fail"):
            self._client.on_connect_fail = self._handle_connect_fail

    def _create_tls(self) -> ssl.SSLContext:
        return ssl.create_default_context()

    async def async_start(self) -> None:
        """Connect and start the network loop."""
        ctx = await self._loop.run_in_executor(None, self._create_tls)
        self._client.tls_set_context(ctx)
        _LOGGER.debug(
            "Connecting to MQTT %s:%s (%s)",
            self._channel.host,
            self._channel.port,
            self._channel.scheme,
        )
        await self._loop.run_in_executor(
            None,
            lambda: self._client.connect_async(
                self._channel.host, self._channel.port, self._channel.keep_alive
            ),
        )
        self._client.loop_start()

    async def async_stop(self) -> None:
        """Disconnect."""

        def _stop() -> None:
            self._client.disconnect()
            self._client.loop_stop()

        await self._loop.run_in_executor(None, _stop)

    # paho callbacks (network thread) -----------------------------------------
    def _handle_connect(self, client, userdata, flags, rc) -> None:  # noqa: ANN001
        if rc == 0:
            _LOGGER.info("Connected to Kenwood World events broker")
            topic = self._channel.events_topic
            if topic:
                client.subscribe(topic, qos=1)
            else:
                _LOGGER.warning("Events channel did not provide a topic")
        else:
            _LOGGER.warning("MQTT connection refused, rc=%s", rc)
        self._loop.call_soon_threadsafe(self._on_connection_change, rc == 0, rc)

    def _handle_disconnect(self, client, userdata, rc) -> None:  # noqa: ANN001
        if rc != 0:
            _LOGGER.warning("Disconnected from events broker, rc=%s", rc)
        self._loop.call_soon_threadsafe(self._on_connection_change, False, rc)

    def _handle_connect_fail(self, client, userdata) -> None:  # noqa: ANN001
        _LOGGER.warning("Cannot reach the events broker %s", self._channel.host)
        self._loop.call_soon_threadsafe(self._on_connection_change, False, -1)

    def _handle_message(self, client, userdata, msg) -> None:  # noqa: ANN001
        self._loop.call_soon_threadsafe(self._on_message, msg.topic, msg.payload)
