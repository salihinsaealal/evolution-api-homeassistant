"""Fetching the groups list of one configured instance."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from .const import EVENT_GROUPS_UPDATED
from .coordinator import EvolutionApiConfigEntry

_LOGGER = logging.getLogger(__name__)


async def async_refresh_groups(
    hass: HomeAssistant, entry: EvolutionApiConfigEntry
) -> list[dict[str, Any]]:
    """Fetch, store and announce the groups of one entry."""
    fetched_with = entry.runtime_data
    groups = await fetched_with.client.fetch_all_groups(get_participants=False)

    # Fetching can take minutes. The entry may have been unloaded, or pointed
    # at another server, in the meantime.
    if (
        entry.state is not ConfigEntryState.LOADED
        or entry.runtime_data.loaded_data != fetched_with.loaded_data
    ):
        _LOGGER.debug("Not storing groups: the entry changed during the refresh")
        return groups

    data = entry.runtime_data
    data.groups = groups
    await data.storage.async_save_groups(groups)
    hass.bus.async_fire(
        EVENT_GROUPS_UPDATED, {"entry_id": entry.entry_id, "count": len(groups)}
    )
    return groups
