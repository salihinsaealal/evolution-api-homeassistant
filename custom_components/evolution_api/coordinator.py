"""Polling and runtime data for the Evolution API integration."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import EvolutionApiAuthError, EvolutionApiClient, EvolutionApiError
from .const import CONF_INSTANCE_ID, DOMAIN
from .storage import EvolutionApiStorage

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL = timedelta(minutes=1)

# Warn after this many bad polls in a row, so that brief reconnects stay quiet.
WARN_AFTER = 3

# What a warning can be about. Also the translation keys.
ISSUE_DISCONNECTED = "disconnected"
ISSUE_UNREACHABLE = "unreachable"


@dataclass
class EvolutionApiData:
    """What a loaded config entry keeps in memory."""

    client: EvolutionApiClient
    storage: EvolutionApiStorage
    coordinator: EvolutionApiCoordinator
    groups: list[dict[str, Any]]
    # A copy of entry.data as it was when the entry was set up.
    loaded_data: dict[str, Any]
    # The device of the instance.
    device_id: str


type EvolutionApiConfigEntry = ConfigEntry[EvolutionApiData]


@callback
def is_ready(entry: EvolutionApiConfigEntry) -> bool:
    """Return whether requests can be sent through the entry.

    That is the case once it is loaded, and already during its first poll.
    """
    if entry.state is ConfigEntryState.LOADED:
        return True
    if entry.state is not ConfigEntryState.SETUP_IN_PROGRESS:
        return False
    # Home Assistant clears runtime_data on unload, but not after a failed
    # setup. What that left behind may be for settings that changed since.
    data: EvolutionApiData | None = getattr(entry, "runtime_data", None)
    return data is not None and data.loaded_data == dict(entry.data)


@callback
def async_key_rejected(
    hass: HomeAssistant, entry: EvolutionApiConfigEntry, used_data: dict[str, Any]
) -> None:
    """Ask for a new API key after the one in used_data was rejected."""
    # The answer may arrive after the entry was removed or got a new key.
    if is_ready(entry) and dict(entry.data) == used_data:
        # This does nothing while the user is already being asked.
        entry.async_start_reauth(hass)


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
        self._bad_polls = 0

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch the connection state."""
        try:
            connection_state = await self.client.get_connection_state()
        except EvolutionApiError as err:
            # A rejected key has its own prompt, which the client started. Not
            # ConfigEntryAuthFailed: that would end polling for good.
            rejected = isinstance(err, EvolutionApiAuthError)
            self._async_update_warning(None if rejected else ISSUE_UNREACHABLE)
            raise UpdateFailed(f"Error communicating with API: {err}") from err

        instance = connection_state.get("instance", {})
        state = instance.get("state", "unknown")
        is_open = str(state).lower() == "open"
        self._async_update_warning(None if is_open else ISSUE_DISCONNECTED)
        return {"state": state, "instance": instance}

    @callback
    def _async_update_warning(self, problem: str | None) -> None:
        """Count a poll, and show the warning that fits, if any."""
        self._bad_polls = self._bad_polls + 1 if problem else 0
        shown = problem if self._bad_polls >= WARN_AFTER else None
        for issue in (ISSUE_DISCONNECTED, ISSUE_UNREACHABLE):
            issue_id = f"{issue}_{self.config_entry.entry_id}"
            if issue != shown:
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)
                continue
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=issue,
                translation_placeholders={"name": self.config_entry.title},
            )

    @callback
    def async_clear_warning(self) -> None:
        """Clear the warning when the entry is unloaded.

        This also restarts the count, so that a poll that is still unanswered
        cannot bring the warning back.
        """
        self._async_update_warning(None)
