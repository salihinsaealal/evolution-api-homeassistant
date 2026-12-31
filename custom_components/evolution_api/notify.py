"""Notify platform for Evolution API: one entity per saved recipient."""
from __future__ import annotations

from typing import Any

from homeassistant.components.notify import (
    DOMAIN as NOTIFY_DOMAIN,
    NotifyEntity,
    NotifyEntityFeature,
)
from homeassistant.config_entries import ConfigEntryState, ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import (
    AddConfigEntryEntitiesCallback,
    async_get_current_platform,
)

from .api import EvolutionApiError
from .const import CONF_TARGET, DOMAIN, SUBENTRY_RECIPIENT
from .coordinator import EvolutionApiConfigEntry
from .recipients import recipient_device_identifier, recipient_unique_id

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EvolutionApiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Keep one entity for each saved recipient."""
    platform = async_get_current_platform()

    @callback
    def _apply_recipients() -> None:
        """Remove deleted recipients, add new ones and update the others in place.

        Reloading the platform instead would drop messages sent meanwhile.
        """
        _remove_deleted_recipients(hass, entry)
        present = {entity.unique_id: entity for entity in platform.entities.values()}
        for subentry in entry.subentries.values():
            if subentry.subentry_type != SUBENTRY_RECIPIENT:
                continue
            if entity := present.get(recipient_unique_id(entry, subentry)):
                entity.async_update_recipient(subentry)
            else:
                async_add_entities(
                    [RecipientNotifyEntity(entry, subentry)],
                    config_subentry_id=subentry.subentry_id,
                )

    async def _async_entry_updated(
        hass: HomeAssistant, entry: EvolutionApiConfigEntry
    ) -> None:
        """Apply changed recipients, unless the entry is being unloaded."""
        if entry.state in (
            ConfigEntryState.SETUP_IN_PROGRESS,
            ConfigEntryState.LOADED,
        ):
            _apply_recipients()

    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    _apply_recipients()


@callback
def _remove_deleted_recipients(
    hass: HomeAssistant, entry: EvolutionApiConfigEntry
) -> None:
    """Remove the entities and devices whose recipient no longer exists.

    Home Assistant does this too, but 2025.3 misses entities whose entity ID
    was changed, because it no longer links those to their recipient.
    """
    recipients = [
        subentry
        for subentry in entry.subentries.values()
        if subentry.subentry_type == SUBENTRY_RECIPIENT
    ]

    entities = er.async_get(hass)
    unique_ids = {recipient_unique_id(entry, subentry) for subentry in recipients}
    for item in er.async_entries_for_config_entry(entities, entry.entry_id):
        if item.domain == NOTIFY_DOMAIN and item.unique_id not in unique_ids:
            entities.async_remove(item.entity_id)

    devices = dr.async_get(hass)
    identifiers = {
        recipient_device_identifier(entry, subentry) for subentry in recipients
    }
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        for domain, identifier in device.identifiers:
            # The device of the instance is identified by the entry ID alone.
            if (
                domain == DOMAIN
                and identifier.startswith(f"{entry.entry_id}_")
                and identifier not in identifiers
            ):
                _remove_device(hass, entry, device)
                break


@callback
def _remove_device(
    hass: HomeAssistant, entry: EvolutionApiConfigEntry, device: dr.DeviceEntry
) -> None:
    """Remove a device from the entry without deleting anyone else's entities."""
    devices = dr.async_get(hass)
    # In newer Home Assistant versions a device has a single config entry, and
    # entities of other integrations outlive it.
    if hasattr(device, "config_entry_id"):
        devices.async_remove_device(device.id)
        return

    if device.config_entries == {entry.entry_id}:
        # The device is about to go, and would take every entity on it along.
        entities = er.async_get(hass)
        for item in er.async_entries_for_device(
            entities, device.id, include_disabled_entities=True
        ):
            if item.config_entry_id != entry.entry_id:
                entities.async_update_entity(item.entity_id, device_id=None)
    # This removes the device as well, unless another config entry uses it.
    devices.async_update_device(device.id, remove_config_entry_id=entry.entry_id)


def _device_name(subentry: ConfigSubentry) -> str:
    """Return the device name of a recipient."""
    return f"WhatsApp {subentry.title}"


class RecipientNotifyEntity(NotifyEntity):
    """Sends messages to one saved recipient."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_features = NotifyEntityFeature.TITLE

    def __init__(
        self, entry: EvolutionApiConfigEntry, subentry: ConfigSubentry
    ) -> None:
        """Initialize the entity."""
        # Kept here because runtime_data goes away on unload, which may happen
        # while a message is being sent.
        self._client = entry.runtime_data.client
        self._entry = entry
        self._subentry = subentry
        self._attr_unique_id = recipient_unique_id(entry, subentry)
        # Newer Home Assistant versions replace via_device with via_device_id.
        via: dict[str, Any] = (
            {"via_device_id": entry.runtime_data.device_id}
            if "via_device_id" in DeviceInfo.__annotations__
            else {"via_device": (DOMAIN, entry.entry_id)}
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, recipient_device_identifier(entry, subentry))},
            name=_device_name(subentry),
            manufacturer="Evolution API",
            model="WhatsApp Recipient",
            **via,
        )

    @callback
    def async_update_recipient(self, subentry: ConfigSubentry) -> None:
        """Use the current name and target of the recipient."""
        self._subentry = subentry
        if self.device_entry is not None:
            # The entity is named after its device and follows this change.
            dr.async_get(self.hass).async_update_device(
                self.device_entry.id, name=_device_name(subentry)
            )

    async def async_send_message(self, message: str, title: str | None = None) -> None:
        """Send a message, with the title in bold above it."""
        if self._subentry.subentry_id not in self._entry.subentries:
            raise HomeAssistantError(
                "This recipient was deleted. Choose another recipient."
            )
        text = f"*{title}*\n{message}" if title else message
        try:
            await self._client.send_text(self._subentry.data[CONF_TARGET], text)
        except EvolutionApiError as err:
            raise HomeAssistantError(str(err)) from err
