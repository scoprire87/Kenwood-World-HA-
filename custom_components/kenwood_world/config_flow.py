"""Config flow for Kenwood World."""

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
    CONF_REFRESH_TOKEN,
    CONF_USER_ID,
    DEFAULT_BASE_URL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


class KenwoodWorldConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Kenwood World."""

    VERSION = 1

    async def _try_login(
        self, user_input: dict[str, Any], errors: dict[str, str]
    ) -> tuple[KenwoodWorldApi, dict[str, Any]] | None:
        api = KenwoodWorldApi(
            async_get_clientsession(self.hass),
            user_input.get(CONF_BASE_URL) or DEFAULT_BASE_URL,
        )
        try:
            await api.login(user_input[CONF_EMAIL], user_input[CONF_PASSWORD])
            user = api.user if api.user and api.user.get("id") else await api.get_user()
        except KenwoodWorldAuthError:
            errors["base"] = "invalid_auth"
        except KenwoodWorldError:
            _LOGGER.exception("Cannot connect to Kenwood World")
            errors["base"] = "cannot_connect"
        else:
            return api, user
        return None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the Kenwood World account."""
        errors: dict[str, str] = {}
        if user_input is not None:
            result = await self._try_login(user_input, errors)
            if result:
                api, user = result
                await self.async_set_unique_id(str(user["id"]))
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=user_input[CONF_EMAIL],
                    data={
                        CONF_EMAIL: user_input[CONF_EMAIL],
                        CONF_BASE_URL: user_input.get(CONF_BASE_URL) or DEFAULT_BASE_URL,
                        CONF_USER_ID: user["id"],
                        CONF_REFRESH_TOKEN: api.refresh_token,
                        CONF_MQTT_CLIENT_ID: str(uuid.uuid4()),
                    },
                )

        schema = vol.Schema(
            {
                vol.Required(CONF_EMAIL): str,
                vol.Required(CONF_PASSWORD): str,
                vol.Optional(CONF_BASE_URL, default=DEFAULT_BASE_URL): str,
            }
        )
        return self.async_show_form(
            step_id="user",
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
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {
                CONF_EMAIL: entry.data[CONF_EMAIL],
                CONF_PASSWORD: user_input[CONF_PASSWORD],
                CONF_BASE_URL: entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL),
            }
            result = await self._try_login(data, errors)
            if result:
                api, _user = result
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_REFRESH_TOKEN: api.refresh_token}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            description_placeholders={"email": entry.data[CONF_EMAIL]},
            errors=errors,
        )
