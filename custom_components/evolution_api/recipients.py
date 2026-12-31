"""Who a message can be sent to."""
from __future__ import annotations

import re

from homeassistant.components.notify import DOMAIN as NOTIFY_DOMAIN
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from .const import CONF_TARGET, DOMAIN, SUBENTRY_RECIPIENT
from .coordinator import EvolutionApiConfigEntry, is_ready

GROUP_SUFFIX = "@g.us"


def normalize_person(value: str) -> str:
    """Return a phone number as digits only."""
    number = re.sub(r"[\s+()-]", "", value)
    if not re.fullmatch(r"[0-9]{7,15}", number):
        raise ValueError("Not a phone number")
    return number


def normalize_group(value: str) -> str:
    """Return a group ID as a full JID."""
    # Older group IDs are "<number>-<timestamp>", so hyphens stay.
    group_id = re.sub(r"[\s+()]", "", value).removesuffix(GROUP_SUFFIX)
    if not re.fullmatch(r"[0-9]+(-[0-9]+)?", group_id):
        raise ValueError("Not a group ID")
    return f"{group_id}{GROUP_SUFFIX}"


def recipient_device_identifier(
    entry: EvolutionApiConfigEntry, subentry: ConfigSubentry
) -> str:
    """Return what identifies the device of a recipient."""
    return f"{entry.entry_id}_{subentry.subentry_id}"


def recipient_unique_id(
    entry: EvolutionApiConfigEntry, subentry: ConfigSubentry
) -> str:
    """Return the unique ID of the notify entity of a recipient."""
    return f"{recipient_device_identifier(entry, subentry)}_notify"


@callback
def _find_recipient(
    hass: HomeAssistant, entity_id: str
) -> tuple[EvolutionApiConfigEntry, ConfigSubentry] | None:
    """Return the server and saved recipient behind an entity."""
    item = er.async_get(hass).async_get(entity_id)
    if (
        item is None
        or item.platform != DOMAIN
        or item.domain != NOTIFY_DOMAIN
        or item.config_entry_id is None
    ):
        return None
    entry: EvolutionApiConfigEntry | None = hass.config_entries.async_get_entry(
        item.config_entry_id
    )
    if entry is None:
        return None
    # Not by config_subentry_id: Home Assistant 2025.3 clears it when the user
    # changes the entity ID.
    for subentry in entry.subentries.values():
        if (
            subentry.subentry_type == SUBENTRY_RECIPIENT
            and recipient_unique_id(entry, subentry) == item.unique_id
        ):
            return entry, subentry
    return None


@callback
def resolve_recipient(
    hass: HomeAssistant, entity_id: str
) -> tuple[EvolutionApiConfigEntry, str]:
    """Return the server and target of the saved recipient behind an entity.

    The errors leave out the entity ID, which can contain a phone number.
    """
    found = _find_recipient(hass, entity_id)
    if found is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="recipient_not_found"
        )
    entry, subentry = found
    if not is_ready(entry):
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="recipient_not_loaded"
        )
    return entry, subentry.data[CONF_TARGET]
