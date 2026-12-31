"""Config flow for Evolution API integration."""
from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
    BooleanSelector,
)

from .api import (
    EvolutionApiAuthError,
    EvolutionApiClient,
    EvolutionApiError,
    EvolutionApiInstanceNotFoundError,
    EvolutionApiLicenseError,
)
from .const import (
    CONF_API_KEY,
    CONF_INSTANCE_ID,
    CONF_SERVER_URL,
    CONF_VERIFY_SSL,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
    SUBENTRY_RECIPIENT,
)
from .subentry_flow import RecipientSubentryFlow

_LOGGER = logging.getLogger(__name__)


def get_user_data_schema(
    defaults: Mapping[str, Any] | None = None
) -> vol.Schema:
    """Get the schema for user data with optional defaults."""
    defaults = defaults or {}
    return vol.Schema(
        {
            vol.Required(
                CONF_SERVER_URL,
                default=defaults.get(CONF_SERVER_URL, ""),
            ): TextSelector(
                TextSelectorConfig(type=TextSelectorType.URL)
            ),
            vol.Required(
                CONF_INSTANCE_ID,
                default=defaults.get(CONF_INSTANCE_ID, ""),
            ): TextSelector(
                TextSelectorConfig(type=TextSelectorType.TEXT)
            ),
            vol.Required(
                CONF_API_KEY,
                default=defaults.get(CONF_API_KEY, ""),
            ): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD)
            ),
            vol.Optional(
                CONF_VERIFY_SSL,
                default=defaults.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL),
            ): BooleanSelector(),
        }
    )


async def _async_check_settings(
    hass: HomeAssistant, settings: Mapping[str, Any]
) -> str | None:
    """Return the form error for these settings, or None if they work."""
    try:
        client = EvolutionApiClient(
            session=async_get_clientsession(hass),
            server_url=settings[CONF_SERVER_URL],
            instance_id=settings[CONF_INSTANCE_ID],
            api_key=settings[CONF_API_KEY],
            verify_ssl=settings.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL),
        )
        return None if await client.check_connection() else "instance_not_connected"
    except EvolutionApiAuthError:
        return "invalid_auth"
    except EvolutionApiInstanceNotFoundError:
        return "instance_not_found"
    except EvolutionApiLicenseError:
        return "license_required"
    except EvolutionApiError as err:
        _LOGGER.error("Error connecting to Evolution API: %s", err)
        return "cannot_connect"
    except Exception:  # pylint: disable=broad-except
        _LOGGER.exception("Unexpected error while checking the settings")
        return "unknown"


def _is_same_instance(one: Mapping[str, Any], other: Mapping[str, Any]) -> bool:
    """Return whether two settings are for the same instance of a server."""
    return one[CONF_INSTANCE_ID] == other[CONF_INSTANCE_ID] and one[
        CONF_SERVER_URL
    ].rstrip("/") == other[CONF_SERVER_URL].rstrip("/")


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Evolution API."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            # Not raise_on_progress: a dialog that asks for the key of this
            # server would hide that the server is already configured.
            await self.async_set_unique_id(
                f"{user_input[CONF_SERVER_URL]}_{user_input[CONF_INSTANCE_ID]}",
                raise_on_progress=False,
            )
            self._abort_if_unique_id_configured()

            error = await _async_check_settings(self.hass, user_input)
            if error is None:
                return self.async_create_entry(
                    title=f"Evolution API ({user_input[CONF_INSTANCE_ID]})",
                    data=user_input,
                )
            errors["base"] = error

        return self.async_show_form(
            step_id="user",
            data_schema=get_user_data_schema(user_input),
            errors=errors,
            description_placeholders={
                "docs_url": "https://doc.evolution-api.com/v2/api-reference",
                "example_url": "https://your-server.com",
            },
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> config_entries.ConfigFlowResult:
        """Ask for a new API key after the server rejected the current one."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Check and save the new API key."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()

        if user_input is not None:
            error = await _async_check_settings(
                self.hass, {**entry.data, **user_input}
            )
            # The server checks the key first, so it is fine even if WhatsApp
            # is disconnected.
            if error in (None, "instance_not_connected"):
                return self._async_save_and_abort(
                    entry, "reauth_successful", data={**entry.data, **user_input}
                )
            errors["base"] = error

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_API_KEY): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    )
                }
            ),
            errors=errors,
            description_placeholders={"name": entry.title},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Change the server details."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()

        if user_input is not None:
            data = {**entry.data, **user_input}
            unique_id = f"{data[CONF_SERVER_URL]}_{data[CONF_INSTANCE_ID]}"
            # The settings are compared too, because up to 1.2.3 changing them on
            # the Configure screen did not change the unique ID.
            if any(
                other.unique_id == unique_id or _is_same_instance(other.data, data)
                for other in self.hass.config_entries.async_entries(DOMAIN)
                if other.entry_id != entry.entry_id
            ):
                return self.async_abort(reason="already_configured")

            error = await _async_check_settings(self.hass, data)
            if error is None:
                return self._async_save_and_abort(
                    entry, "reconfigure_successful", data=data, unique_id=unique_id
                )
            errors["base"] = error

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=get_user_data_schema({**entry.data, **(user_input or {})}),
            errors=errors,
        )

    @callback
    def _async_save_and_abort(
        self, entry: config_entries.ConfigEntry, reason: str, **changes: Any
    ) -> config_entries.ConfigFlowResult:
        """Save changes to an entry, get it running with them, and finish."""
        self.hass.config_entries.async_update_entry(entry, **changes)
        # A loaded entry has an update listener that reloads it if needed. One
        # that is not loaded, such as after a failed setup, has none.
        if (
            entry.state is not config_entries.ConfigEntryState.LOADED
            and entry.state.recoverable
        ):
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_abort(reason=reason)

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: config_entries.ConfigEntry
    ) -> dict[str, type[config_entries.ConfigSubentryFlow]]:
        """Return what can be added to a server."""
        return {SUBENTRY_RECIPIENT: RecipientSubentryFlow}

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> OptionsFlowHandler:
        """Get the options flow for this handler."""
        return OptionsFlowHandler()


class OptionsFlowHandler(config_entries.OptionsFlow):
    """Handle options flow for Evolution API."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Manage the options."""
        errors: dict[str, str] = {}

        if user_input is not None:
            new_data = {**self.config_entry.data, **user_input}
            error = await _async_check_settings(self.hass, new_data)
            if error is None:
                self.hass.config_entries.async_update_entry(
                    self.config_entry,
                    data=new_data,
                    unique_id=self._unique_id_for(new_data),
                )
                return self.async_create_entry(title="", data={})
            errors["base"] = "cannot_connect" if error == "unknown" else error

        return self.async_show_form(
            step_id="init",
            data_schema=get_user_data_schema(self.config_entry.data),
            errors=errors,
        )

    def _unique_id_for(self, data: Mapping[str, Any]) -> str | None:
        """Return the unique ID for new settings, unless another entry has it."""
        unique_id = f"{data[CONF_SERVER_URL]}_{data[CONF_INSTANCE_ID]}"
        if any(
            other.unique_id == unique_id
            for other in self.hass.config_entries.async_entries(DOMAIN)
            if other.entry_id != self.config_entry.entry_id
        ):
            return self.config_entry.unique_id
        return unique_id
