"""Button platform for Evolution API."""
from __future__ import annotations

import logging

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import EvolutionApiError
from .const import EVENT_CONNECTION_UPDATED
from .coordinator import EvolutionApiConfigEntry
from .entity import EvolutionApiEntity
from .groups import async_refresh_groups

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EvolutionApiConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the buttons of a config entry."""
    async_add_entities([RefreshGroupsButton(entry), RefreshConnectionButton(entry)])


class RefreshGroupsButton(EvolutionApiEntity, ButtonEntity):
    """Button to refresh the groups list."""

    _attr_icon = "mdi:account-group-outline"
    _attr_translation_key = "refresh_groups"

    def __init__(self, entry: EvolutionApiConfigEntry) -> None:
        """Initialize the button."""
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_refresh_groups"

    async def async_press(self) -> None:
        """Handle the button press."""
        try:
            await async_refresh_groups(self.hass, self._entry)
        except EvolutionApiError as err:
            _LOGGER.error("Failed to refresh groups: %s", err)


class RefreshConnectionButton(EvolutionApiEntity, ButtonEntity):
    """Button to refresh the connection status."""

    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_icon = "mdi:refresh"
    _attr_translation_key = "refresh_connection"

    def __init__(self, entry: EvolutionApiConfigEntry) -> None:
        """Initialize the button."""
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_refresh_connection"

    async def async_press(self) -> None:
        """Handle the button press."""
        data = self._entry.runtime_data
        info = await data.client.get_instance_info()
        self.hass.bus.async_fire(
            EVENT_CONNECTION_UPDATED,
            {"entry_id": self._entry.entry_id, "state": info.get("state")},
        )
        await data.coordinator.async_request_refresh()
