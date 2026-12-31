"""Base entity for the Evolution API integration."""
from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import CONF_INSTANCE_ID, CONF_SERVER_URL, DOMAIN
from .coordinator import EvolutionApiConfigEntry


def instance_device_info(entry: EvolutionApiConfigEntry) -> DeviceInfo:
    """Describe the device of a configured instance."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=f"Evolution API ({entry.data[CONF_INSTANCE_ID]})",
        manufacturer="Evolution API",
        model="WhatsApp Instance",
        configuration_url=entry.data[CONF_SERVER_URL],
    )


class EvolutionApiEntity(Entity):
    """An entity on the device of one configured instance."""

    _attr_has_entity_name = True

    def __init__(self, entry: EvolutionApiConfigEntry) -> None:
        """Initialize the entity."""
        self._entry = entry
        self._instance_id: str = entry.data[CONF_INSTANCE_ID]
        self._server_url: str = entry.data[CONF_SERVER_URL]
        self._attr_device_info = instance_device_info(entry)
