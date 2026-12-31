"""Notify platform for Evolution API: one entity per saved recipient."""
from __future__ import annotations

from homeassistant.components.notify import NotifyEntity, NotifyEntityFeature
from homeassistant.config_entries import ConfigEntryState, ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import (
    AddConfigEntryEntitiesCallback,
    async_get_current_platform,
)

from .api import EvolutionApiError
from .const import CONF_TARGET, DOMAIN, SUBENTRY_RECIPIENT
from .coordinator import EvolutionApiConfigEntry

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
        """Add missing entities and update the others in place.

        Reloading the platform instead would drop messages sent meanwhile.
        Home Assistant itself removes the entity of a deleted recipient.
        """
        present = {entity.unique_id: entity for entity in platform.entities.values()}
        for subentry in entry.subentries.values():
            if subentry.subentry_type != SUBENTRY_RECIPIENT:
                continue
            if entity := present.get(_unique_id(entry, subentry)):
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


def _device_identifier(entry: EvolutionApiConfigEntry, subentry: ConfigSubentry) -> str:
    """Return what identifies the device of a recipient."""
    return f"{entry.entry_id}_{subentry.subentry_id}"


def _unique_id(entry: EvolutionApiConfigEntry, subentry: ConfigSubentry) -> str:
    """Return the unique ID of the entity of a recipient."""
    return f"{_device_identifier(entry, subentry)}_notify"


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
        self._subentry = subentry
        self._attr_unique_id = _unique_id(entry, subentry)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, _device_identifier(entry, subentry))},
            name=_device_name(subentry),
            manufacturer="Evolution API",
            model="WhatsApp Recipient",
        )
        # Newer Home Assistant versions replace via_device with via_device_id.
        if "via_device_id" in DeviceInfo.__optional_keys__:
            self._attr_device_info["via_device_id"] = entry.runtime_data.device_id
        else:
            self._attr_device_info["via_device"] = (DOMAIN, entry.entry_id)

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
        text = f"*{title}*\n{message}" if title else message
        try:
            await self._client.send_text(self._subentry.data[CONF_TARGET], text)
        except EvolutionApiError as err:
            raise HomeAssistantError(str(err)) from err
