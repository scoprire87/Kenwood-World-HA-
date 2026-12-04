"""Sensors for Kenwood World appliances."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfMass, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import KenwoodWorldConfigEntry
from . import events as ev
from .entity import KenwoodWorldEntity
from .events import ApplianceState


@dataclass(frozen=True, kw_only=True)
class KenwoodSensorDescription(SensorEntityDescription):
    """Describes a Kenwood World sensor."""

    value_fn: Callable[[ApplianceState], Any]


def _num(key: str) -> Callable[[ApplianceState], Any]:
    return lambda state: state.number(key)


SENSORS: tuple[KenwoodSensorDescription, ...] = (
    KenwoodSensorDescription(
        key="status",
        translation_key="status",
        device_class=SensorDeviceClass.ENUM,
        options=ev.STATUS_VALUES,
        value_fn=lambda state: state.status,
    ),
    KenwoodSensorDescription(
        key=ev.TEMPERATURE,
        translation_key="temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=_num(ev.TEMPERATURE),
    ),
    KenwoodSensorDescription(
        key=ev.TEMPERATURE_SETPOINT,
        translation_key="temperature_setpoint",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=_num(ev.TEMPERATURE_SETPOINT),
    ),
    KenwoodSensorDescription(
        key=ev.REMAINING_TIME,
        translation_key="remaining_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        suggested_unit_of_measurement=UnitOfTime.MINUTES,
        value_fn=_num(ev.REMAINING_TIME),
    ),
    KenwoodSensorDescription(
        key=ev.ELAPSED_TIME,
        translation_key="elapsed_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        suggested_unit_of_measurement=UnitOfTime.MINUTES,
        value_fn=_num(ev.ELAPSED_TIME),
    ),
    KenwoodSensorDescription(
        key=ev.DURATION,
        translation_key="duration",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        suggested_unit_of_measurement=UnitOfTime.MINUTES,
        value_fn=_num(ev.DURATION),
    ),
    KenwoodSensorDescription(
        key=ev.PROGRESS,
        translation_key="progress",
        native_unit_of_measurement=PERCENTAGE,
        value_fn=lambda state: state.number(ev.PROGRESS)
        if state.number(ev.PROGRESS) is not None
        else state.number(ev.PROGRAM_PROGRESS),
    ),
    KenwoodSensorDescription(
        key=ev.WEIGHT,
        translation_key="weight",
        device_class=SensorDeviceClass.WEIGHT,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfMass.GRAMS,
        value_fn=_num(ev.WEIGHT),
    ),
    KenwoodSensorDescription(
        key=ev.SPEED,
        translation_key="speed",
        value_fn=lambda state: state.text(ev.SPEED),
    ),
    KenwoodSensorDescription(
        key=ev.SETTING,
        translation_key="setting",
        value_fn=lambda state: state.text(ev.SETTING),
        entity_registry_enabled_default=False,
    ),
    KenwoodSensorDescription(
        key=ev.CAPABILITY_STATE,
        translation_key="capability_state",
        value_fn=lambda state: state.text(ev.CAPABILITY_STATE),
    ),
    KenwoodSensorDescription(
        key=ev.ACTION_REQUIRED_MESSAGE,
        translation_key="message",
        value_fn=lambda state: state.text(ev.ACTION_REQUIRED_MESSAGE),
    ),
    KenwoodSensorDescription(
        key=ev.ERROR_CODE,
        translation_key="error_code",
        value_fn=lambda state: state.text(ev.ERROR_CODE),
    ),
    KenwoodSensorDescription(
        key=ev.PROGRAM,
        translation_key="program",
        value_fn=lambda state: state.text(ev.PROGRAM),
    ),
    KenwoodSensorDescription(
        key="last_event",
        translation_key="last_event",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda state: (state.last_event or {}).get("type"),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KenwoodWorldConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up sensors."""
    hub = entry.runtime_data
    async_add_entities(
        KenwoodWorldSensor(hub, appliance, description)
        for appliance in hub.appliances.values()
        for description in SENSORS
    )


class KenwoodWorldSensor(KenwoodWorldEntity, SensorEntity):
    """A Kenwood World sensor."""

    entity_description: KenwoodSensorDescription

    @property
    def native_value(self) -> Any:
        """Current value."""
        return self.entity_description.value_fn(self.appliance.state)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Expose raw data on the diagnostic sensor (useful to map new events)."""
        if self.entity_description.key != "last_event":
            return None
        return {
            "last_event": self.appliance.state.last_event,
            "values": self.appliance.state.values,
        }
