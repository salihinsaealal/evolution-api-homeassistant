"""Diagnostics for the Evolution API integration.

The file is attached to public bug reports, so it is built from a list of
harmless facts. Nothing is copied over from the entry or the server as it is.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from .const import (
    CONF_KIND,
    CONF_VERIFY_SSL,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
    KIND_GROUP,
    KIND_PERSON,
    SUBENTRY_RECIPIENT,
)
from .coordinator import EvolutionApiConfigEntry

# The states of an Evolution API instance.
_STATES = ("open", "connecting", "close")


def _connection_state(state: str) -> str:
    """Return the state if it is a known one, as the server could say anything."""
    state = state.lower()
    return state if state in _STATES else "other"


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: EvolutionApiConfigEntry
) -> dict[str, Any]:
    """Return the diagnostics of one server."""
    integration = await async_get_integration(hass, DOMAIN)
    kinds = Counter(
        subentry.data.get(CONF_KIND)
        for subentry in entry.subentries.values()
        if subentry.subentry_type == SUBENTRY_RECIPIENT
    )
    connection_state = last_update_success = groups_count = None
    # What an entry that is not loaded left in memory may be out of date.
    if entry.state is ConfigEntryState.LOADED:
        coordinator = entry.runtime_data.coordinator
        last_update_success = coordinator.last_update_success
        # After a failed poll the coordinator still has the previous answer.
        if last_update_success:
            connection_state = _connection_state(coordinator.data["state"])
        groups_count = len(entry.runtime_data.groups)

    return {
        "integration_version": str(integration.version),
        "verify_ssl": bool(entry.data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)),
        "connection_state": connection_state,
        "last_update_success": last_update_success,
        "groups_count": groups_count,
        "recipients": {kind: kinds[kind] for kind in (KIND_PERSON, KIND_GROUP)},
    }
