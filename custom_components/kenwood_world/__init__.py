"""The Kenwood World integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

from .api import KenwoodWorldAuthError, KenwoodWorldError
from .const import CONF_PLATFORM, PLATFORM_ME
from .hub import BaseHub, MeHub, WorldHub

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR]

type KenwoodWorldConfigEntry = ConfigEntry[BaseHub]


async def async_setup_entry(hass: HomeAssistant, entry: KenwoodWorldConfigEntry) -> bool:
    """Set up Kenwood World from a config entry."""
    hub_cls = MeHub if entry.data.get(CONF_PLATFORM) == PLATFORM_ME else WorldHub
    hub = hub_cls(hass, entry)
    try:
        await hub.async_setup()
    except KenwoodWorldAuthError as err:
        await hub.async_unload()
        raise ConfigEntryAuthFailed(str(err)) from err
    except KenwoodWorldError as err:
        await hub.async_unload()
        raise ConfigEntryNotReady(str(err)) from err

    entry.runtime_data = hub
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: KenwoodWorldConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_unload()
    return unloaded
