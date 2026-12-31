"""Polling and runtime data for the Evolution API integration."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import EvolutionApiClient, EvolutionApiError
from .const import CONF_INSTANCE_ID
from .storage import EvolutionApiStorage

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL = timedelta(minutes=1)


@dataclass
class EvolutionApiData:
    """What a loaded config entry keeps in memory."""

    client: EvolutionApiClient
    storage: EvolutionApiStorage
    coordinator: EvolutionApiCoordinator
    groups: list[dict[str, Any]]
    # A copy of entry.data as it was when the entry was set up.
    loaded_data: dict[str, Any]


type EvolutionApiConfigEntry = ConfigEntry[EvolutionApiData]


class EvolutionApiCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Poll the connection state of one instance."""

    config_entry: EvolutionApiConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: EvolutionApiConfigEntry,
        client: EvolutionApiClient,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"Evolution API {entry.data[CONF_INSTANCE_ID]}",
            update_interval=SCAN_INTERVAL,
        )
        self.client = client

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch the connection state."""
        try:
            connection_state = await self.client.get_connection_state()
        except EvolutionApiError as err:
            raise UpdateFailed(f"Error communicating with API: {err}") from err

        instance = connection_state.get("instance", {})
        return {"state": instance.get("state", "unknown"), "instance": instance}
