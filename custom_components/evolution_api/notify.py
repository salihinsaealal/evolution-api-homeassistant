"""Notify platform for Evolution API: one entity per saved recipient."""
from __future__ import annotations

from homeassistant.components.notify import NotifyEntity, NotifyEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import EvolutionApiError
from .const import DOMAIN
from .coordinator import EvolutionApiConfigEntry
from .recipients import Recipient, saved_recipients

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EvolutionApiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up an entity for each saved recipient."""
    recipients = saved_recipients(entry)
    entry.runtime_data.loaded_recipients = recipients
    for subentry_id, recipient in recipients.items():
        async_add_entities(
            [RecipientNotifyEntity(entry, subentry_id, recipient)],
            config_subentry_id=subentry_id,
        )


class RecipientNotifyEntity(NotifyEntity):
    """Sends messages to one saved recipient."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_features = NotifyEntityFeature.TITLE

    def __init__(
        self, entry: EvolutionApiConfigEntry, subentry_id: str, recipient: Recipient
    ) -> None:
        """Initialize the entity."""
        # Kept here because runtime_data goes away on unload, which may happen
        # while a message is being sent.
        self._client = entry.runtime_data.client
        self._target = recipient.target
        self._attr_unique_id = f"{entry.entry_id}_{subentry_id}_notify"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_{subentry_id}")},
            name=f"WhatsApp {recipient.name}",
            manufacturer="Evolution API",
            model="WhatsApp Recipient",
        )
        # Newer Home Assistant versions replace via_device with via_device_id.
        if "via_device_id" in DeviceInfo.__optional_keys__:
            self._attr_device_info["via_device_id"] = entry.runtime_data.device_id
        else:
            self._attr_device_info["via_device"] = (DOMAIN, entry.entry_id)

    async def async_send_message(self, message: str, title: str | None = None) -> None:
        """Send a message, with the title in bold above it."""
        text = f"*{title}*\n{message}" if title else message
        try:
            await self._client.send_text(self._target, text)
        except EvolutionApiError as err:
            raise HomeAssistantError(str(err)) from err
