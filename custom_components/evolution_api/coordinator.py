"""Polling and runtime data for the Evolution API integration."""
from __future__ import annotations

import logging
import time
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
# Polls can also be asked for, so the trouble has to have lasted as well. That
# is two minutes, less a little because the polling timer can fire early.
WARN_AFTER_SECONDS = 115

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
        client.on_unauthorized = self._async_check_key
        self._bad_polls = 0
        self._bad_since = 0.0

    @property
    def _is_current(self) -> bool:
        """Return whether the settings polled with are still in use.

        Answers can arrive after the entry was changed, unloaded or removed.
        """
        entry = self.config_entry
        return (
            is_ready(entry)
            and entry.runtime_data.coordinator is self
            and entry.runtime_data.loaded_data == dict(entry.data)
        )

    @callback
    def _async_check_key(self) -> None:
        """Poll soon, because another request was answered with a 401.

        That does not prove that the key is wrong: the server also passes on
        the 401 of a host it fetches a file from. Only a poll can tell.
        """
        if self._is_current:
            # In the background, so that an unload does not wait for the answer.
            self.config_entry.async_create_background_task(
                self.hass, self.async_request_refresh(), "evolution_api key check"
            )

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch the connection state."""
        try:
            instance = await self.client.get_connection_state()
        except EvolutionApiAuthError as err:
            # The prompt for a new key takes the place of a warning. Raising
            # ConfigEntryAuthFailed instead would end polling for good.
            self._async_update_warning(None)
            if self._is_current:
                # This does nothing while the user is already being asked.
                self.config_entry.async_start_reauth(self.hass)
            raise UpdateFailed(f"Error communicating with API: {err}") from err
        except EvolutionApiError as err:
            self._async_update_warning(ISSUE_UNREACHABLE)
            raise UpdateFailed(f"Error communicating with API: {err}") from err

        state = instance.get("state")
        if not isinstance(state, str):
            # Something answered, but it did not say anything about WhatsApp.
            state = "unknown"
            self._async_update_warning(ISSUE_UNREACHABLE)
        elif state.lower() == "open":
            self._async_update_warning(None)
        else:
            self._async_update_warning(ISSUE_DISCONNECTED)
        return {"state": state, "instance": instance}

    @callback
    def _async_update_warning(self, problem: str | None) -> None:
        """Count a poll, and show the warning that fits, if any."""
        self._bad_polls = self._bad_polls + 1 if problem else 0
        if self._bad_polls == 1:
            self._bad_since = time.monotonic()
        lasted = (
            self._bad_polls >= WARN_AFTER
            and time.monotonic() - self._bad_since >= WARN_AFTER_SECONDS
        )
        shown = problem if lasted else None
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
