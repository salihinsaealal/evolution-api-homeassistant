"""The Evolution API integration."""
from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import EvolutionApiClient
from .const import (
    CONF_API_KEY,
    CONF_INSTANCE_ID,
    CONF_SERVER_URL,
    CONF_VERIFY_SSL,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
)
from .coordinator import (
    EvolutionApiConfigEntry,
    EvolutionApiCoordinator,
    EvolutionApiData,
)
from .media import get_media_content
from .services import async_setup_services
from .storage import EvolutionApiStorage

__all__ = ["get_media_content"]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS = [Platform.SENSOR, Platform.BUTTON, Platform.MEDIA_PLAYER]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions, which exist whether or not a server is loaded."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: EvolutionApiConfigEntry) -> bool:
    """Set up Evolution API from a config entry."""
    client = EvolutionApiClient(
        session=async_get_clientsession(hass),
        server_url=entry.data[CONF_SERVER_URL],
        instance_id=entry.data[CONF_INSTANCE_ID],
        api_key=entry.data[CONF_API_KEY],
        verify_ssl=entry.data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL),
    )

    storage = EvolutionApiStorage(hass, entry)
    await storage.async_load()

    coordinator = EvolutionApiCoordinator(hass, entry, client)
    entry.runtime_data = EvolutionApiData(
        client=client,
        storage=storage,
        coordinator=coordinator,
        groups=storage.get_groups(),
        loaded_data=dict(entry.data),
    )

    # Actions already work during this poll, because runtime_data is set.
    # Not async_config_entry_first_refresh(): an unreachable server must not
    # fail setup, so that actions work as soon as it is back.
    await coordinator.async_refresh()

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    entry.async_on_unload(entry.add_update_listener(async_reload_entry))

    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: EvolutionApiConfigEntry
) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_reload_entry(
    hass: HomeAssistant, entry: EvolutionApiConfigEntry
) -> None:
    """Reload the config entry after it changed."""
    await hass.config_entries.async_reload(entry.entry_id)
