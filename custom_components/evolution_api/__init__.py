"""The Evolution API integration."""
from __future__ import annotations

from functools import partial

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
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
    async_key_rejected,
)
from .entity import instance_device_info
from .media import get_media_content
from .services import async_setup_services
from .storage import EvolutionApiStorage

__all__ = ["get_media_content"]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS = [
    Platform.SENSOR,
    Platform.BUTTON,
    Platform.MEDIA_PLAYER,
    Platform.NOTIFY,
]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions, which exist whether or not a server is loaded."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: EvolutionApiConfigEntry) -> bool:
    """Set up Evolution API from a config entry."""
    # First of all, so that no change made during setup is missed.
    entry.async_on_unload(entry.add_update_listener(async_entry_updated))

    loaded_data = dict(entry.data)
    client = EvolutionApiClient(
        session=async_get_clientsession(hass),
        server_url=loaded_data[CONF_SERVER_URL],
        instance_id=loaded_data[CONF_INSTANCE_ID],
        api_key=loaded_data[CONF_API_KEY],
        verify_ssl=loaded_data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL),
        on_key_rejected=partial(async_key_rejected, hass, entry, loaded_data),
    )

    storage = EvolutionApiStorage(hass, entry)
    await storage.async_load()

    # The devices of the recipients refer to this one, so it has to exist first.
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, **instance_device_info(entry)
    )

    coordinator = EvolutionApiCoordinator(hass, entry, client)
    entry.async_on_unload(coordinator.async_clear_warning)
    entry.runtime_data = EvolutionApiData(
        client=client,
        storage=storage,
        coordinator=coordinator,
        groups=storage.get_groups(),
        loaded_data=loaded_data,
        device_id=device.id,
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: EvolutionApiConfigEntry
) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_entry_updated(
    hass: HomeAssistant, entry: EvolutionApiConfigEntry
) -> None:
    """Reload the config entry if its settings changed.

    The notify platform applies changes to the recipients itself.
    """
    # Home Assistant holds this lock while it sets up, unloads or removes the
    # entry. Only after that is it clear whether the new settings are in use.
    async with entry.setup_lock:
        if (
            entry.state is not ConfigEntryState.LOADED
            or dict(entry.data) == entry.runtime_data.loaded_data
        ):
            return
    await hass.config_entries.async_reload(entry.entry_id)
