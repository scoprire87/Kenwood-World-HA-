"""Config flow for Kenwood World / Kenwood Me."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any
import uuid

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import KenwoodWorldApi, KenwoodWorldAuthError, KenwoodWorldError
from .const import (
    CONF_BASE_URL,
    CONF_MQTT_CLIENT_ID,
    CONF_PLATFORM,
    CONF_REFRESH_TOKEN,
    CONF_USER_ID,
    DEFAULT_BASE_URL,
    DOMAIN,
    PLATFORM_ME,
    PLATFORM_WORLD,
)
from .kos_api import KenwoodMeApi

_LOGGER = logging.getLogger(__name__)

TITLES = {PLATFORM_WORLD: "Kenwood World", PLATFORM_ME: "Kenwood Me"}


async def _login(
    hass, platform: str, data: dict[str, Any]
) -> tuple[str, str]:  # noqa: ANN001
    """Log in and return (user_id, refresh_token)."""
    session = async_get_clientsession(hass)
    if platform == PLATFORM_ME:
        api = KenwoodMeApi(session)
        await api.login(data[CONF_EMAIL], data[CONF_PASSWORD])
        user = await api.get_user()
        user_id = (user or {}).get("user_id") or data[CONF_EMAIL].lower()
        return str(user_id), api.refresh_token
    world = KenwoodWorldApi(session, data.get(CONF_BASE_URL) or DEFAULT_BASE_URL)
    await world.login(data[CONF_EMAIL], data[CONF_PASSWORD])
    user = world.user if isinstance(world.user, dict) and world.user.get("id") else await world.get_user()
    return str(user["id"]), world.refresh_token


class KenwoodWorldConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow."""

    VERSION = 1

    def __init__(self) -> None:
        self._platform = PLATFORM_WORLD

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose which app the account belongs to."""
        return self.async_show_menu(step_id="user", menu_options=[PLATFORM_WORLD, PLATFORM_ME])

    async def async_step_world(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Kenwood World account (Cooking Chef XL, kCook Multi Smart, CookEasy+)."""
        self._platform = PLATFORM_WORLD
        schema = vol.Schema(
            {
                vol.Required(CONF_EMAIL): str,
                vol.Required(CONF_PASSWORD): str,
                vol.Optional(CONF_BASE_URL, default=DEFAULT_BASE_URL): str,
            }
        )
        return await self._account_step("world", schema, user_input)

    async def async_step_me(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Kenwood Me account (new generation appliances)."""
        self._platform = PLATFORM_ME
        schema = vol.Schema(
            {vol.Required(CONF_EMAIL): str, vol.Required(CONF_PASSWORD): str}
        )
        return await self._account_step("me", schema, user_input)

    async def _account_step(
        self, step_id: str, schema: vol.Schema, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                user_id, refresh_token = await _login(self.hass, self._platform, user_input)
            except KenwoodWorldAuthError:
                errors["base"] = "invalid_auth"
            except KenwoodWorldError:
                _LOGGER.exception("Cannot connect to %s", TITLES[self._platform])
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(f"{self._platform}_{user_id}")
                self._abort_if_unique_id_configured()
                data = {
                    CONF_PLATFORM: self._platform,
                    CONF_EMAIL: user_input[CONF_EMAIL],
                    CONF_USER_ID: user_id,
                    CONF_REFRESH_TOKEN: refresh_token,
                }
                if self._platform == PLATFORM_WORLD:
                    data[CONF_BASE_URL] = user_input.get(CONF_BASE_URL) or DEFAULT_BASE_URL
                    data[CONF_MQTT_CLIENT_ID] = str(uuid.uuid4())
                return self.async_create_entry(
                    title=f"{TITLES[self._platform]} ({user_input[CONF_EMAIL]})",
                    data=data,
                )
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start re-authentication."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the password again."""
        entry = self._get_reauth_entry()
        platform = entry.data.get(CONF_PLATFORM, PLATFORM_WORLD)
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]}
            try:
                _user_id, refresh_token = await _login(self.hass, platform, data)
            except KenwoodWorldAuthError:
                errors["base"] = "invalid_auth"
            except KenwoodWorldError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_REFRESH_TOKEN: refresh_token}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            description_placeholders={
                "email": entry.data[CONF_EMAIL],
                "app": TITLES[platform],
            },
            errors=errors,
        )
