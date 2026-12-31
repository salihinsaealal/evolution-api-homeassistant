"""Adding and editing saved recipients."""
from __future__ import annotations

import asyncio
import logging
from collections import Counter
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .api import EvolutionApiNumberError
from .const import (
    CONF_KIND,
    CONF_NAME,
    CONF_REFRESH,
    CONF_TARGET,
    KIND_GROUP,
    KIND_PERSON,
)
from .coordinator import EvolutionApiConfigEntry, is_ready
from .groups import async_refresh_groups
from .recipients import normalize_group, normalize_person

_LOGGER = logging.getLogger(__name__)

PERSON_SUFFIX = "@s.whatsapp.net"

# The browser starts listening for the end of a progress step only once it
# shows that step. A step that ends sooner would leave it waiting forever, so
# quick answers skip the progress step and slow ones keep it for a while.
PROGRESS_AFTER = 3
PROGRESS_AT_LEAST = 3


def _clean_name(value: Any) -> str:
    """Return a name from the server, or nothing if it is unusable."""
    return " ".join(value.split()) if isinstance(value, str) else ""


def _group_names(groups: list[Any]) -> dict[str, str]:
    """Return the name of each usable group by JID."""
    names = {}
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("id"), str):
            continue
        try:
            jid = normalize_group(group["id"])
        except ValueError:
            continue
        names[jid] = _clean_name(group.get("subject")) or jid
    return names


def _person_names(contacts: list[Any]) -> dict[str, str]:
    """Return the name of each usable contact by phone number."""
    names = {}
    for contact in contacts:
        if not isinstance(contact, dict):
            continue
        jid = contact.get("remoteJid")
        name = _clean_name(contact.get("pushName"))
        if not name or not isinstance(jid, str) or not jid.endswith(PERSON_SUFFIX):
            continue
        try:
            names[normalize_person(jid.removesuffix(PERSON_SUFFIX))] = name
        except ValueError:
            continue
    return names


class RecipientSubentryFlow(ConfigSubentryFlow):
    """Add or edit a person or group that messages are sent to."""

    def __init__(self) -> None:
        """Initialize the flow."""
        self._kind = KIND_GROUP
        # Names by target, or None until the list was looked up.
        self._names: dict[str, str] | None = None
        self._list_failed = False
        self._values: dict[str, Any] = {}
        self._load: asyncio.Task[None] | None = None
        self._progress: asyncio.Task[Any] | None = None
        # The typed target the user was asked to check the name for.
        self._name_asked_for: str | None = None

    @callback
    def async_remove(self) -> None:
        """Stop fetching when the dialog is closed."""
        if self._load is not None:
            self._load.cancel()

    @property
    def _entry(self) -> EvolutionApiConfigEntry:
        """Return the server the recipient belongs to."""
        return self.hass.config_entries.async_get_known_entry(self.handler[0])

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ask what kind of recipient to add."""
        return self.async_show_menu(
            step_id="user", menu_options=[KIND_GROUP, KIND_PERSON]
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Edit a recipient."""
        subentry = self._get_reconfigure_subentry()
        self._values = {
            CONF_TARGET: subentry.data[CONF_TARGET],
            CONF_NAME: subentry.title,
        }
        return await self._async_handle_form(subentry.data[CONF_KIND], None)

    async def async_step_group(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Choose a group."""
        return await self._async_handle_form(KIND_GROUP, user_input)

    async def async_step_person(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Choose a person."""
        return await self._async_handle_form(KIND_PERSON, user_input)

    async def async_step_load(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Fetch the list, showing progress if that takes long."""
        if self._progress is None:
            load = self.hass.async_create_task(self._async_load_names())
            self._load = load
            await asyncio.wait({load}, timeout=PROGRESS_AFTER)
            if load.done():
                return self._show_form()

            async def _finish() -> None:
                await asyncio.gather(load, asyncio.sleep(PROGRESS_AT_LEAST))

            self._progress = self.hass.async_create_task(_finish())

        if not self._progress.done():
            return self.async_show_progress(
                step_id="load",
                progress_action="load_list",
                progress_task=self._progress,
            )
        self._progress = None
        return self.async_show_progress_done(next_step_id=self._kind)

    async def _async_load_names(self) -> None:
        """Fetch the list. On failure the names known so far stay."""
        self._names = self._names or {}
        self._list_failed = True
        entry = self._entry
        if not is_ready(entry):
            return
        try:
            if self._kind == KIND_GROUP:
                self._names = _group_names(await async_refresh_groups(self.hass, entry))
            else:
                self._names = _person_names(
                    await entry.runtime_data.client.find_contacts()
                )
        except Exception as err:  # pylint: disable=broad-except
            # Typing a value has to stay possible, whatever went wrong.
            _LOGGER.debug("Could not load the %s list: %r", self._kind, err)
            return
        self._list_failed = False

    def _stored_group_names(self) -> dict[str, str]:
        """Return the stored groups, if they are those of this server."""
        entry = self._entry
        if not is_ready(entry) or not entry.runtime_data.storage.groups_owned:
            return {}
        return _group_names(entry.runtime_data.storage.get_groups())

    async def _async_handle_form(
        self, kind: str, user_input: dict[str, Any] | None
    ) -> SubentryFlowResult:
        """Show the form, or save what was entered."""
        self._kind = kind
        if user_input is None:
            if self._names is None and kind == KIND_GROUP:
                self._names = self._stored_group_names() or None
            if self._names is None:
                return await self.async_step_load()
            return self._show_form()

        refresh = user_input.pop(CONF_REFRESH, False)
        self._values = user_input
        if refresh:
            return await self.async_step_load()
        return await self._async_save(
            user_input.get(CONF_TARGET, ""), user_input.get(CONF_NAME, "").strip()
        )

    async def _async_save(self, entered: str, name: str) -> SubentryFlowResult:
        """Save the recipient, or show the form again with what is wrong."""
        if not entered.strip():
            return self._show_form({CONF_TARGET: "target_required"})
        try:
            if self._kind == KIND_GROUP:
                target = normalize_group(entered)
            else:
                target = normalize_person(entered)
        except ValueError:
            error = "invalid_group" if self._kind == KIND_GROUP else "invalid_number"
            return self._show_form({CONF_TARGET: error})

        edited = (
            self._get_reconfigure_subentry()
            if self.source == SOURCE_RECONFIGURE
            else None
        )
        if any(
            subentry.unique_id == target and subentry is not edited
            for subentry in self._entry.subentries.values()
        ):
            if edited is None:
                return self.async_abort(reason="already_configured")
            return self._show_form({CONF_TARGET: "already_configured"})

        names = self._names or {}
        picked = entered in names
        name = name or names.get(entered, "")
        if not name:
            return self._show_form({CONF_NAME: "name_required"})

        target_changed = edited is None or edited.data[CONF_TARGET] != target
        if edited is not None and target_changed and name == edited.title.strip():
            # The form was prefilled with this name, which may be that of the
            # previous recipient.
            if picked:
                name = names[entered]
            elif self._name_asked_for != target:
                self._name_asked_for = target
                return self._show_form({CONF_NAME: "name_unchanged"})

        if (
            self._kind == KIND_PERSON
            and not picked
            and target_changed
            and await self._async_is_not_on_whatsapp(target)
        ):
            return self._show_form({CONF_TARGET: "not_on_whatsapp"})

        if edited is not None:
            return self.async_update_and_abort(
                self._entry,
                edited,
                title=name,
                unique_id=target,
                data_updates={CONF_TARGET: target},
            )
        return self.async_create_entry(
            title=name,
            data={CONF_TARGET: target, CONF_KIND: self._kind},
            unique_id=target,
        )

    async def _async_is_not_on_whatsapp(self, number: str) -> bool:
        """Return whether the server is sure the number is not on WhatsApp."""
        entry = self._entry
        if not is_ready(entry):
            return False
        try:
            result = await entry.runtime_data.client.check_is_whatsapp([number])
        except EvolutionApiNumberError:
            return True
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.debug("Could not check the number: %r", err)
            return False
        if not isinstance(result, list):
            return False
        # A lone answer without a number can only be about the one sent.
        unnamed = number if len(result) == 1 else None
        return any(
            isinstance(item, dict)
            and item.get("number", unnamed) == number
            and item.get("exists") is False
            for item in result
        )

    def _show_form(self, errors: dict[str, str] | None = None) -> SubentryFlowResult:
        """Show the list and the name field."""
        names = self._names or {}
        same_name = Counter(name.casefold() for name in names.values())
        options = [
            SelectOptionDict(
                value=target,
                label=f"{name} ({target})"
                if name != target
                and (self._kind == KIND_PERSON or same_name[name.casefold()] > 1)
                else name,
            )
            for target, name in sorted(
                names.items(), key=lambda item: (item[1].casefold(), item[0])
            )
        ]
        # The target is optional here so that the list can be refreshed
        # without one. Saving checks it.
        schema: dict[vol.Marker, Any] = {
            vol.Optional(CONF_TARGET): SelectSelector(
                SelectSelectorConfig(
                    options=options,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(CONF_NAME): TextSelector(),
        }
        if self._kind == KIND_GROUP:
            schema[vol.Optional(CONF_REFRESH, default=False)] = BooleanSelector()

        errors = dict(errors or {})
        if self._list_failed:
            errors["base"] = "list_not_loaded"
        return self.async_show_form(
            step_id=self._kind,
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(schema), self._values
            ),
            errors=errors,
        )
