"""Binary sensors for Kenwood World appliances."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import KenwoodWorldConfigEntry
from . import events as ev
from .entity import KenwoodWorldEntity
from .events import ApplianceState


@dataclass(frozen=True, kw_only=True)
class KenwoodBinaryDescription(BinarySensorEntityDescription):
    """Describes a Kenwood World binary sensor."""

    value_fn: Callable[[ApplianceState], bool | None]


BINARY_SENSORS: tuple[KenwoodBinaryDescription, ...] = (
    KenwoodBinaryDescription(
        key="running",
        translation_key="running",
        device_class=BinarySensorDeviceClass.RUNNING,
        value_fn=lambda state: None
        if state.status is None
        else state.status in ("running", "operating", "busy"),
    ),
    KenwoodBinaryDescription(
        key="problem",
        translation_key="problem",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda state: state.problem,
    ),
    KenwoodBinaryDescription(
        key=ev.HEATING,
        translation_key="heating",
        device_class=BinarySensorDeviceClass.HEAT,
        value_fn=lambda state: state.boolean(ev.HEATING),
    ),
    KenwoodBinaryDescription(
        key=ev.REMOTE_CONTROL_ENABLED,
        translation_key="remote_control_enabled",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda state: state.boolean(ev.REMOTE_CONTROL_ENABLED),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KenwoodWorldConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up binary sensors."""
    hub = entry.runtime_data
    async_add_entities(
        KenwoodWorldBinarySensor(hub, appliance, description)
        for appliance in hub.appliances.values()
        for description in BINARY_SENSORS
    )
    async_add_entities([KenwoodWorldCloudConnected(hub)])


class KenwoodWorldBinarySensor(KenwoodWorldEntity, BinarySensorEntity):
    """A Kenwood World binary sensor."""

    entity_description: KenwoodBinaryDescription

    @property
    def is_on(self) -> bool | None:
        """Current value."""
        return self.entity_description.value_fn(self.appliance.state)


class KenwoodWorldCloudConnected(BinarySensorEntity):
    """Connectivity of the realtime cloud channel (always available)."""

    _attr_has_entity_name = False
    _attr_should_poll = True
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, hub) -> None:  # noqa: ANN001
        self.hub = hub
        self._attr_unique_id = f"{hub.entry.entry_id}_cloud_connected"
        self._attr_name = "Kenwood World cloud"

    @property
    def is_on(self) -> bool:
        """True while subscribed to the events broker."""
        return self.hub.connected
