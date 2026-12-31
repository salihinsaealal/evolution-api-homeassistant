"""The Evolution API integration."""
from __future__ import annotations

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
)
from .entity import instance_device_info
from .media import get_media_content
from .recipients import saved_recipients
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
    )

    storage = EvolutionApiStorage(hass, entry)
    await storage.async_load()

    # The devices of the recipients refer to this one, so it has to exist first.
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, **instance_device_info(entry)
    )

    coordinator = EvolutionApiCoordinator(hass, entry, client)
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
    platforms = list(PLATFORMS)
    if entry.runtime_data.loaded_recipients is None:
        # A refresh of the recipients failed halfway. Older Home Assistant
        # versions fail to unload a platform that is not loaded.
        platforms.remove(Platform.NOTIFY)
    return await hass.config_entries.async_unload_platforms(entry, platforms)


async def async_entry_updated(
    hass: HomeAssistant, entry: EvolutionApiConfigEntry
) -> None:
    """Apply a change to the config entry."""
    # Home Assistant holds this lock while it sets up, unloads or removes the
    # entry. Waiting for it applies changes one at a time and never during
    # any of those.
    async with entry.setup_lock:
        if entry.state is not ConfigEntryState.LOADED:
            # The next setup reads the current settings and recipients.
            return
        if dict(entry.data) == entry.runtime_data.loaded_data:
            await _async_refresh_recipients(hass, entry)
            return
    await hass.config_entries.async_reload(entry.entry_id)


async def _async_refresh_recipients(
    hass: HomeAssistant, entry: EvolutionApiConfigEntry
) -> None:
    """Reload only the notify platform, if the recipients changed.

    A full reload would briefly take down the actions and the other entities.
    The caller holds entry.setup_lock.
    """
    data = entry.runtime_data
    if data.loaded_recipients == saved_recipients(entry):
        return
    if data.loaded_recipients is not None:
        data.loaded_recipients = None
        await hass.config_entries.async_unload_platforms(entry, [Platform.NOTIFY])
    # The platform fills in loaded_recipients again.
    await hass.config_entries.async_forward_entry_setups(entry, [Platform.NOTIFY])
