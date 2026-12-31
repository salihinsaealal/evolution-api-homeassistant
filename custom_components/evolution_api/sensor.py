"""Sensor platform for Evolution API."""
from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import EVENT_GROUPS_UPDATED
from .coordinator import EvolutionApiConfigEntry, EvolutionApiCoordinator
from .entity import EvolutionApiEntity

PARALLEL_UPDATES = 0

# More would make the attributes too large for the recorder.
MAX_LISTED_GROUPS = 50


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EvolutionApiConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the sensors of a config entry."""
    # The first poll happens here so that a slow server delays only the sensors.
    # Not async_config_entry_first_refresh(): an unreachable server must not
    # fail setup. The sensors recover on a later poll.
    await entry.runtime_data.coordinator.async_refresh()

    async_add_entities(
        [EvolutionApiConnectionSensor(entry), EvolutionApiGroupsSensor(entry)]
    )


class EvolutionApiConnectionSensor(
    EvolutionApiEntity, CoordinatorEntity[EvolutionApiCoordinator], SensorEntity
):
    """Sensor showing the connection status of the WhatsApp instance."""

    _attr_icon = "mdi:whatsapp"
    _attr_translation_key = "connection_status"

    def __init__(self, entry: EvolutionApiConfigEntry) -> None:
        """Initialize the sensor."""
        EvolutionApiEntity.__init__(self, entry)
        CoordinatorEntity.__init__(self, entry.runtime_data.coordinator)
        self._attr_unique_id = f"{entry.entry_id}_connection_status"

    @property
    def native_value(self) -> str:
        """Return the state of the sensor."""
        if self.coordinator.data:
            return self.coordinator.data["state"].lower()
        return "unknown"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return extra state attributes."""
        attributes = {
            "instance_id": self._instance_id,
            "server_url": self._server_url,
        }
        if self.coordinator.data:
            instance = self.coordinator.data["instance"]
            attributes |= {
                "owner": instance.get("owner", ""),
                "profile_name": instance.get("profileName", ""),
                "profile_picture": instance.get("profilePictureUrl", ""),
            }
        return attributes


class EvolutionApiGroupsSensor(EvolutionApiEntity, SensorEntity):
    """Sensor showing the number of groups, which are fetched only on demand."""

    _attr_icon = "mdi:account-group"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_translation_key = "groups"

    def __init__(self, entry: EvolutionApiConfigEntry) -> None:
        """Initialize the sensor."""
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_groups_count"
        self._groups: list[dict[str, Any]] = []
        self._last_updated: str | None = None

    async def async_added_to_hass(self) -> None:
        """Show the stored groups and listen for refreshed ones."""
        await super().async_added_to_hass()
        data = self._entry.runtime_data
        if data.groups:
            self._groups = data.groups
            self._last_updated = data.storage.get_groups_last_updated()
        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_GROUPS_UPDATED, self._handle_groups_updated
            )
        )

    @callback
    def _handle_groups_updated(self, event: Event) -> None:
        """Show the groups that were just stored."""
        if event.data.get("entry_id") == self._entry.entry_id:
            data = self._entry.runtime_data
            self._groups = data.groups
            self._last_updated = data.storage.get_groups_last_updated()
            self.async_write_ha_state()

    @property
    def native_value(self) -> int:
        """Return the number of groups."""
        return len(self._groups)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return extra state attributes."""
        return {
            "groups": [
                {
                    "id": group.get("id", ""),
                    "name": group.get("subject", ""),
                    "participants": group.get("size", 0),
                }
                for group in self._groups[:MAX_LISTED_GROUPS]
            ],
            "total_groups": len(self._groups),
            "last_updated": self._last_updated or "Never",
        }
