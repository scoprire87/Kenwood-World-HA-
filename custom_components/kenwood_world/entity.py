"""Base entity for Kenwood World."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity, EntityDescription

from .const import DOMAIN, MANUFACTURER, SIGNAL_APPLIANCE_UPDATE
from .hub import Appliance, KenwoodWorldHub


class KenwoodWorldEntity(Entity):
    """Push-updated entity bound to one appliance."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self, hub: KenwoodWorldHub, appliance: Appliance, description: EntityDescription
    ) -> None:
        self.hub = hub
        self.appliance = appliance
        self.entity_description = description
        self._attr_unique_id = f"{appliance.id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, appliance.id)},
            manufacturer=MANUFACTURER,
            model=appliance.model,
            name=appliance.name,
            serial_number=appliance.native_id,
        )

    @property
    def available(self) -> bool:
        """Available while the realtime channel is connected."""
        return self.hub.mqtt_connected

    async def async_added_to_hass(self) -> None:
        """Subscribe to appliance updates."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_APPLIANCE_UPDATE.format(self.appliance.id),
                self.async_write_ha_state,
            )
        )
