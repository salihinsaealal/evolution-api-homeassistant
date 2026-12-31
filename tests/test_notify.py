"""Tests for the notify entities of saved recipients."""
from __future__ import annotations

import asyncio
import logging
from types import MappingProxyType
from unittest.mock import patch

import aiohttp
import pytest
from homeassistant.config_entries import (
    SIGNAL_CONFIG_ENTRY_CHANGED,
    ConfigEntryState,
    ConfigSubentry,
)
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

DOMAIN = "evolution_api"
FAMILY = "notify.whatsapp_family_group"
FAMILY_JID = "120363000000000001@g.us"
ALICE = "notify.whatsapp_alice"
ALICE_NUMBER = "60111111111"
SEND_TEXT = "https://evo.test/message/sendText/main"
BOB = "notify.whatsapp_bob"
BOB_NUMBER = "60122222222"


def _recipient(name: str, target: str, subentry_type: str = "recipient"):
    kind = "group" if "@" in target else "person"
    return ConfigSubentry(
        data=MappingProxyType({"target": target, "kind": kind}),
        subentry_type=subentry_type,
        title=name,
        unique_id=target,
    )


def _add(hass, entry, name: str, target: str) -> ConfigSubentry:
    subentry = _recipient(name, target)
    hass.config_entries.async_add_subentry(entry, subentry)
    return subentry


def _edit(hass, entry, subentry, **changes) -> None:
    hass.config_entries.async_update_subentry(entry, subentry, **changes)


async def _send(hass, entity_id: str, message: str = "hi", **data) -> None:
    await hass.services.async_call(
        "notify",
        "send_message",
        {"entity_id": entity_id, "message": message, **data},
        blocking=True,
    )


def _sent(api) -> list[tuple[str, dict]]:
    return [(url, body) for method, url, _, body in api.requests if method == "POST"]


def _text(target: str, text: str) -> dict:
    return {"number": target, "text": text, "linkPreview": True}


def _notify_ids(hass) -> set[str]:
    return set(hass.states.async_entity_ids("notify"))


def _usable(hass, entity_id: str) -> bool:
    state = hass.states.get(entity_id)
    return state is not None and state.state != "unavailable"


@pytest.fixture
async def family(hass, entry, setup_entry) -> ConfigSubentry:
    """Return a saved group on a loaded server."""
    await setup_entry(entry)
    subentry = _add(hass, entry, "Family Group", FAMILY_JID)
    await hass.async_block_till_done()
    return subentry


async def test_recipient_gets_entity_and_device(hass, entry, family, caplog) -> None:
    """A recipient is an entity on its own device below the instance."""
    assert _notify_ids(hass) == {FAMILY}
    item = er.async_get(hass).async_get(FAMILY)
    assert item.unique_id == f"{entry.entry_id}_{family.subentry_id}_notify"
    assert item.config_subentry_id == family.subentry_id

    devices = dr.async_get(hass)
    device = devices.async_get(item.device_id)
    (instance,) = (
        item
        for item in dr.async_entries_for_config_entry(devices, entry.entry_id)
        if item.identifiers == {(DOMAIN, entry.entry_id)}
    )
    assert device.identifiers == {(DOMAIN, f"{entry.entry_id}_{family.subentry_id}")}
    assert device.name == "WhatsApp Family Group"
    assert device.via_device_id == instance.id
    assert "deprecated" not in caplog.text


async def test_state_shows_no_recipient_details(hass, family) -> None:
    """Attributes are recorded, so they must not hold the number or JID."""
    assert dict(hass.states.get(FAMILY).attributes) == {
        "friendly_name": "WhatsApp Family Group",
        "supported_features": 1,
    }


@pytest.mark.parametrize(
    ("data", "text"),
    [
        ({}, "hi"),
        ({"title": "Alert"}, "*Alert*\nhi"),
        ({"title": ""}, "hi"),
    ],
)
async def test_send(hass, api, family, data, text) -> None:
    """A message goes to the recipient, with the title in bold above it."""
    await _send(hass, FAMILY, **data)

    assert _sent(api) == [(SEND_TEXT, _text(FAMILY_JID, text))]


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (
            {"status": 500, "text": "Connection Closed"},
            "WhatsApp is disconnected. "
            "Open the Evolution API manager and scan the QR code.",
        ),
        (
            {"status": 500, "text": f"cannot send to {FAMILY_JID}"},
            "The server returned error 500: cannot send to [number]",
        ),
        (
            {"exc": aiohttp.ClientConnectionError()},
            "Could not reach the Evolution API server. "
            "Check the server URL and that the server is running.",
        ),
        (
            {"text": '{"key": '},
            "Evolution API sent a reply that could not be read.",
        ),
    ],
)
async def test_failed_send(hass, api, family, answer, message) -> None:
    """A failure says why, without the recipient."""
    api.respond("post", "https://evo.test/message/", **answer)

    with pytest.raises(HomeAssistantError) as err:
        await _send(hass, FAMILY)

    assert str(err.value) == message
    assert _usable(hass, FAMILY)


async def test_rename_keeps_entity_id(hass, api, entry, family) -> None:
    """A new name shows on the device while automations keep working."""
    _edit(hass, entry, family, title="Relatives")
    await hass.async_block_till_done()

    assert _notify_ids(hass) == {FAMILY}
    assert hass.states.get(FAMILY).name == "WhatsApp Relatives"
    device_id = er.async_get(hass).async_get(FAMILY).device_id
    assert dr.async_get(hass).async_get(device_id).name == "WhatsApp Relatives"
    await _send(hass, FAMILY)
    assert _sent(api) == [(SEND_TEXT, _text(FAMILY_JID, "hi"))]


async def test_new_target_is_used(hass, api, entry, family) -> None:
    """Messages go to the changed target."""
    other = "120363000000000002@g.us"
    _edit(hass, entry, family, data={"target": other, "kind": "group"})
    await hass.async_block_till_done()

    await _send(hass, FAMILY)

    assert _sent(api) == [(SEND_TEXT, _text(other, "hi"))]


async def test_delete_removes_entity_and_device(hass, entry, family) -> None:
    """Nothing is left of a deleted recipient, and the others stay."""
    _add(hass, entry, "Alice", ALICE_NUMBER)
    await hass.async_block_till_done()

    hass.config_entries.async_remove_subentry(entry, family.subentry_id)
    await hass.async_block_till_done()

    assert _notify_ids(hass) == {ALICE}
    assert er.async_get(hass).async_get(FAMILY) is None
    names = {
        device.name
        for device in dr.async_entries_for_config_entry(
            dr.async_get(hass), entry.entry_id
        )
    }
    assert names == {"Evolution API (main)", "WhatsApp Alice"}


async def test_only_recipients_create_entities(hass, entry, setup_entry) -> None:
    """Other kinds of subentries are ignored."""
    await setup_entry(entry)

    hass.config_entries.async_add_subentry(
        entry, _recipient("Other", "60133333333", "something_else")
    )
    await hass.async_block_till_done()

    assert _notify_ids(hass) == set()


async def test_last_sent_time_survives_changes(hass, entry, family) -> None:
    """The time of the last message is kept when recipients change."""
    await _send(hass, FAMILY)
    sent_at = hass.states.get(FAMILY).state

    _add(hass, entry, "Alice", ALICE_NUMBER)
    _edit(hass, entry, family, title="Relatives")
    await hass.async_block_till_done()

    assert hass.states.get(FAMILY).state == sent_at != "unknown"


async def test_other_recipients_are_never_interrupted(
    hass, api, entry, family
) -> None:
    """A message to one recipient gets through at every moment of a change."""
    sends = []
    gone = []

    @callback
    def _send_now(*args) -> None:
        sends.append(hass.async_create_task(_send(hass, FAMILY, f"{len(sends)}")))

    @callback
    def _state_changed(event) -> None:
        state = event.data["new_state"]
        lost = state is None or state.state == "unavailable"
        if event.data["entity_id"] != FAMILY:
            _send_now()
        elif lost:
            gone.append(state)
            _send_now()

    unsubscribe = [
        async_dispatcher_connect(hass, SIGNAL_CONFIG_ENTRY_CHANGED, _send_now),
        hass.bus.async_listen("state_changed", _state_changed),
        hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _send_now),
        hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, _send_now),
    ]

    async def _changed() -> None:
        for _ in range(20):
            _send_now()
            await asyncio.sleep(0)
        await hass.async_block_till_done()

    alice = _add(hass, entry, "Alice", ALICE_NUMBER)
    await _changed()
    _edit(hass, entry, alice, title="Alice B")
    await _changed()
    _edit(hass, entry, alice, data={"target": BOB_NUMBER, "kind": "person"})
    _edit(hass, entry, alice, title="Bob")
    await _changed()
    hass.config_entries.async_remove_subentry(entry, alice.subentry_id)
    await _changed()
    # Otherwise they would send while Home Assistant shuts down.
    for stop_listening in unsubscribe:
        stop_listening()

    # The listeners sent some as well, in the middle of the changes.
    assert len(sends) > 4 * 20
    received = {int(body["text"]) for _, body in _sent(api)}
    assert set(range(len(sends))) - received == set()
    assert gone == []


async def test_edit_keeps_entity_available(hass, api, entry, family) -> None:
    """An edited recipient can be messaged at once, at its new target."""
    states = []
    hass.bus.async_listen("state_changed", lambda event: states.append(event.data))

    _edit(
        hass, entry, family, title="Bob", data={"target": BOB_NUMBER, "kind": "person"}
    )
    await _send(hass, FAMILY)
    await hass.async_block_till_done()

    assert _sent(api) == [(SEND_TEXT, _text(BOB_NUMBER, "hi"))]
    assert states
    for data in states:
        assert data["new_state"] and data["new_state"].state != "unavailable"


@pytest.mark.parametrize("reachable", [True, False])
async def test_recipient_changes_interrupt_nothing(
    hass, api, entry, setup_entry, reachable
) -> None:
    """Adding, editing and deleting a recipient leaves everything else alone."""
    if not reachable:
        api.respond("get", "https://evo.test/", exc=aiohttp.ClientConnectionError())
    await setup_entry(entry)
    client = entry.runtime_data.client
    speaker = "media_player.evolution_api_main_voice_speaker"
    sensor = "sensor.evolution_api_main_connection_status"
    assert _usable(hass, speaker)
    assert _usable(hass, sensor) is reachable

    disturbed = []

    def _state_changed(event) -> None:
        if not event.data["entity_id"].startswith("notify."):
            disturbed.append(event.data)

    hass.bus.async_listen("state_changed", _state_changed)
    hass.bus.async_listen(
        "service_removed", lambda event: disturbed.append(event.data)
    )

    subentry = _add(hass, entry, "Alice", ALICE_NUMBER)
    await hass.async_block_till_done()
    assert _usable(hass, ALICE)
    _edit(hass, entry, subentry, title="Alice B")
    await hass.async_block_till_done()
    assert _usable(hass, ALICE)
    hass.config_entries.async_remove_subentry(entry, subentry.subentry_id)
    await hass.async_block_till_done()
    assert _notify_ids(hass) == set()

    assert disturbed == []
    assert hass.services.has_service(DOMAIN, "send_text")
    assert entry.runtime_data.client is client
    # No new poll either.
    assert api.requests == []


async def test_changes_in_quick_succession(hass, entry, setup_entry, caplog) -> None:
    """Changes made while an earlier one is applied all take effect."""
    await setup_entry(entry)

    first = _add(hass, entry, "Family Group", FAMILY_JID)
    _add(hass, entry, "Alice", ALICE_NUMBER)
    await asyncio.sleep(0)
    _edit(hass, entry, first, title="Relatives")
    third = _add(hass, entry, "Bob", BOB_NUMBER)
    await asyncio.sleep(0)
    hass.config_entries.async_remove_subentry(entry, third.subentry_id)
    await hass.async_block_till_done()

    names = {hass.states.get(entity_id).name for entity_id in _notify_ids(hass)}
    assert names == {"WhatsApp Relatives", "WhatsApp Alice"}
    assert all(_usable(hass, entity_id) for entity_id in _notify_ids(hass))
    assert not [record for record in caplog.records if record.levelname == "ERROR"]


async def test_changed_server_reloads_everything(hass, api, entry, family) -> None:
    """New settings apply to the entities as well."""
    client = entry.runtime_data.client

    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "server_url": "https://evo2.test"}
    )
    await hass.async_block_till_done()
    api.clear()
    await _send(hass, FAMILY)

    assert entry.runtime_data.client is not client
    assert [url for url, _ in _sent(api)] == ["https://evo2.test/message/sendText/main"]


async def test_changed_title_touches_nothing(hass, entry, family) -> None:
    """Renaming the server in the UI does not reload anything."""
    client = entry.runtime_data.client
    changes = []
    hass.bus.async_listen("state_changed", changes.append)

    hass.config_entries.async_update_entry(entry, title="Home")
    await hass.async_block_till_done()

    assert changes == []
    assert entry.runtime_data.client is client


async def test_recipient_added_during_first_poll(
    hass, api, starting_entry, first_answer
) -> None:
    """A recipient added while the server is slow to answer is not lost."""
    # Let the notify platform finish, so that it has not seen the recipient.
    async with asyncio.timeout(2):
        while "evolution_api.notify" not in hass.config.components:
            await asyncio.sleep(0.01)
    assert starting_entry.state is ConfigEntryState.SETUP_IN_PROGRESS

    _add(hass, starting_entry, "Alice", ALICE_NUMBER)
    async with asyncio.timeout(2):
        while not hass.states.get(ALICE):
            await asyncio.sleep(0.01)

    assert starting_entry.state is ConfigEntryState.SETUP_IN_PROGRESS
    await _send(hass, ALICE)
    assert _sent(api) == [(SEND_TEXT, _text(ALICE_NUMBER, "hi"))]
    first_answer.set()
    await hass.async_block_till_done()
    assert starting_entry.state is ConfigEntryState.LOADED
    assert _usable(hass, ALICE)


async def test_settings_changed_during_first_poll(
    hass, api, starting_entry, first_answer
) -> None:
    """Settings changed while the server is slow to answer are used."""
    hass.config_entries.async_update_entry(
        starting_entry, data={**starting_entry.data, "server_url": "https://evo2.test"}
    )
    first_answer.set()
    await hass.async_block_till_done()
    api.clear()

    await hass.services.async_call(
        DOMAIN, "send_text", {"target": "60123", "message": "hi"}, blocking=True
    )

    assert [url for url, _ in _sent(api)] == ["https://evo2.test/message/sendText/main"]


async def test_existing_recipients_work_during_first_poll(
    hass, api, entry, first_answer
) -> None:
    """Saved recipients can be messaged before the server answers the poll."""

    async def _poll(method, url, data):
        await first_answer.wait()
        return AiohttpClientMockResponse(method, url, json={})

    api.respond("get", "https://evo.test/instance/", side_effect=_poll)
    entry.add_to_hass(hass)
    _add(hass, entry, "Alice", ALICE_NUMBER)
    setup = hass.async_create_task(async_setup_component(hass, DOMAIN, {}))
    async with asyncio.timeout(2):
        while not hass.states.get(ALICE):
            await asyncio.sleep(0.01)
    assert entry.state is ConfigEntryState.SETUP_IN_PROGRESS

    await _send(hass, ALICE)

    assert _sent(api) == [(SEND_TEXT, _text(ALICE_NUMBER, "hi"))]
    first_answer.set()
    assert await setup
    await hass.async_block_till_done()


@pytest.mark.parametrize("change", ["recipient", "settings"])
async def test_send_in_progress_finishes(hass, api, entry, family, change) -> None:
    """A change does not cut off a message that is being sent."""
    sending = asyncio.Event()
    answer = asyncio.Event()

    async def _answer(method, url, data):
        sending.set()
        await answer.wait()
        return AiohttpClientMockResponse(method, url, json={})

    api.respond("post", "https://evo.test/message/", side_effect=_answer)
    send = hass.async_create_background_task(_send(hass, FAMILY), "send")
    async with asyncio.timeout(2):
        await sending.wait()

    client = entry.runtime_data.client
    if change == "recipient":
        _edit(hass, entry, family, title="Relatives")
    else:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "api_key": "key-9"}
        )
    # Not async_block_till_done(), which would wait for the message.
    async with asyncio.timeout(2):
        while not _usable(hass, FAMILY) or (
            hass.states.get(FAMILY).name != "WhatsApp Relatives"
            if change == "recipient"
            else entry.runtime_data.client is client
        ):
            await asyncio.sleep(0.01)
    assert not send.done()
    answer.set()
    await send
    await hass.async_block_till_done()

    assert _sent(api) == [(SEND_TEXT, _text(FAMILY_JID, "hi"))]
    assert _usable(hass, FAMILY)
    if change == "recipient":
        assert hass.states.get(FAMILY).state != "unknown"


async def test_delete_during_own_send(hass, api, entry, family, caplog) -> None:
    """A message being sent finishes although its recipient is deleted."""
    sending = asyncio.Event()
    answer = asyncio.Event()

    async def _answer(method, url, data):
        sending.set()
        await answer.wait()
        return AiohttpClientMockResponse(method, url, json={})

    api.respond("post", "https://evo.test/message/", side_effect=_answer)
    caplog.clear()
    send = hass.async_create_background_task(_send(hass, FAMILY), "send")
    async with asyncio.timeout(2):
        await sending.wait()

    hass.config_entries.async_remove_subentry(entry, family.subentry_id)
    # Not async_block_till_done(), which would wait for the message.
    async with asyncio.timeout(2):
        while hass.states.get(FAMILY):
            await asyncio.sleep(0.01)
    assert not send.done()
    answer.set()
    await send
    await hass.async_block_till_done()

    assert _sent(api) == [(SEND_TEXT, _text(FAMILY_JID, "hi"))]
    assert hass.states.get(FAMILY) is None
    assert er.async_get(hass).async_get(FAMILY) is None
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


@pytest.mark.parametrize("action", ["async_unload", "async_reload", "async_remove"])
async def test_changes_while_unloading(hass, api, entry, family, action, caplog) -> None:
    """A change made while the entry unloads neither fails nor reloads it."""
    unloaded = asyncio.Event()
    proceed = asyncio.Event()
    unload_platforms = hass.config_entries.async_unload_platforms

    async def _unload(*args):
        result = await unload_platforms(*args)
        unloaded.set()
        await proceed.wait()
        return result

    with patch.object(hass.config_entries, "async_unload_platforms", _unload):
        task = hass.async_create_task(
            getattr(hass.config_entries, action)(entry.entry_id)
        )
        async with asyncio.timeout(2):
            await unloaded.wait()
        _add(hass, entry, "Bob", BOB_NUMBER)
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "api_key": "key-9"}
        )
        await asyncio.sleep(0)
        proceed.set()
        result = await task
        await hass.async_block_till_done()

    if action == "async_remove":
        assert result == {"require_restart": False}
        assert _notify_ids(hass) == set()
    elif action == "async_unload":
        assert result is True
        assert entry.state is ConfigEntryState.NOT_LOADED
        assert hass.states.get(BOB) is None
    else:
        assert result is True
        assert entry.state is ConfigEntryState.LOADED
        assert _usable(hass, FAMILY)
        api.clear()
        await _send(hass, BOB)
        assert [request[2] for request in api.requests] == ["key-9"]
    assert not [record for record in caplog.records if record.levelname == "ERROR"]


async def test_failed_recipient_does_not_affect_others(hass, api, entry, family) -> None:
    """If one recipient cannot be added, the others can. A change retries it."""
    alice = _recipient("Alice", ALICE_NUMBER)
    register = er.EntityRegistry.async_get_or_create

    def _register(self, domain, platform, unique_id, **kwargs):
        if alice.subentry_id in unique_id:
            raise HomeAssistantError("Cannot be added")
        return register(self, domain, platform, unique_id, **kwargs)

    with patch.object(er.EntityRegistry, "async_get_or_create", _register):
        hass.config_entries.async_add_subentry(entry, alice)
        _add(hass, entry, "Bob", BOB_NUMBER)
        await hass.async_block_till_done()
        assert hass.states.get(ALICE) is None
        await _send(hass, FAMILY)
        await _send(hass, BOB)
        assert len(_sent(api)) == 2

    _edit(hass, entry, family, title="Relatives")
    await hass.async_block_till_done()

    for entity_id in (FAMILY, ALICE, BOB):
        assert _usable(hass, entity_id)


async def test_failed_recipient_during_setup(hass, api, entry, setup_entry) -> None:
    """A recipient that cannot be added at startup leaves the rest working."""
    entry.add_to_hass(hass)
    alice = _add(hass, entry, "Alice", ALICE_NUMBER)
    _add(hass, entry, "Family Group", FAMILY_JID)
    _add(hass, entry, "Bob", BOB_NUMBER)
    register = er.EntityRegistry.async_get_or_create

    def _register(self, domain, platform, unique_id, **kwargs):
        if alice.subentry_id in unique_id:
            raise HomeAssistantError("Cannot be added")
        return register(self, domain, platform, unique_id, **kwargs)

    with patch.object(er.EntityRegistry, "async_get_or_create", _register):
        await setup_entry(entry)

    assert entry.state is ConfigEntryState.LOADED
    assert _notify_ids(hass) == {FAMILY, BOB}
    await _send(hass, FAMILY)
    await _send(hass, BOB)
    assert [body["number"] for _, body in _sent(api)] == [FAMILY_JID, BOB_NUMBER]


def _rename_entity(hass) -> str:
    """Give the entity of the family group another entity ID."""
    new_id = "notify.relatives"
    er.async_get(hass).async_update_entity(FAMILY, new_entity_id=new_id)
    return new_id


def _left_behind(hass, entry) -> tuple[set[str], set[str]]:
    """Return the notify entities and the devices of the entry."""
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    return (
        {item.entity_id for item in entities if item.domain == "notify"},
        {device.name for device in devices},
    )


async def test_delete_after_entity_id_change(hass, api, entry, family) -> None:
    """A deleted recipient is gone and unreachable whatever its entity ID was."""
    _add(hass, entry, "Alice", ALICE_NUMBER)
    await hass.async_block_till_done()
    renamed = _rename_entity(hass)
    await hass.async_block_till_done()
    assert _usable(hass, renamed)

    hass.config_entries.async_remove_subentry(entry, family.subentry_id)
    await hass.async_block_till_done()

    assert _notify_ids(hass) == {ALICE}
    assert _left_behind(hass, entry) == (
        {ALICE},
        {"Evolution API (main)", "WhatsApp Alice"},
    )
    await _send(hass, renamed)
    assert _sent(api) == []
    await _send(hass, ALICE)
    assert _sent(api) == [(SEND_TEXT, _text(ALICE_NUMBER, "hi"))]


async def test_delete_right_after_entity_id_change(hass, api, entry, family) -> None:
    """The change of the entity ID does not bring the entity back."""
    _rename_entity(hass)
    hass.config_entries.async_remove_subentry(entry, family.subentry_id)
    await hass.async_block_till_done()

    assert _notify_ids(hass) == set()
    assert _left_behind(hass, entry) == (set(), {"Evolution API (main)"})


async def test_delete_keeps_other_devices(hass, entry, family) -> None:
    """Only devices of recipients are removed."""
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "something-else")},
        name="Other",
    )
    _rename_entity(hass)
    await hass.async_block_till_done()

    hass.config_entries.async_remove_subentry(entry, family.subentry_id)
    await hass.async_block_till_done()

    assert _left_behind(hass, entry) == (set(), {"Evolution API (main)", "Other"})


async def test_delete_after_entity_id_change_while_unloaded(
    hass, api, entry, family
) -> None:
    """Loading the entry removes what is left of a recipient deleted before."""
    _add(hass, entry, "Alice", ALICE_NUMBER)
    await hass.async_block_till_done()
    renamed = _rename_entity(hass)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.config_entries.async_remove_subentry(entry, family.subentry_id)
    await hass.async_block_till_done()

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _notify_ids(hass) == {ALICE}
    assert _left_behind(hass, entry) == (
        {ALICE},
        {"Evolution API (main)", "WhatsApp Alice"},
    )
    api.clear()
    await _send(hass, renamed)
    assert _sent(api) == []
    await _send(hass, ALICE)
    assert _sent(api) == [(SEND_TEXT, _text(ALICE_NUMBER, "hi"))]


async def test_deleted_recipient_is_never_messaged(hass, api, entry, family) -> None:
    """An entity that outlives its recipient refuses to send."""
    renamed = _rename_entity(hass)
    await hass.async_block_till_done()
    # After a failed unload the entities stay, but changes are not applied.
    with patch.object(
        hass.config_entries, "async_unload_platforms", return_value=False
    ):
        assert not await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.FAILED_UNLOAD
    await entry.runtime_data.coordinator.async_shutdown()
    hass.config_entries.async_remove_subentry(entry, family.subentry_id)

    if hass.states.get(renamed):
        with pytest.raises(HomeAssistantError, match="recipient was deleted"):
            await _send(hass, renamed)
    else:
        # Newer Home Assistant versions remove the entity themselves.
        await _send(hass, renamed)

    assert _sent(api) == []


async def test_delete_renamed_during_own_send(hass, api, entry, family) -> None:
    """A message being sent finishes although its renamed entity is removed."""
    renamed = _rename_entity(hass)
    await hass.async_block_till_done()
    sending = asyncio.Event()
    answer = asyncio.Event()

    async def _answer(method, url, data):
        sending.set()
        await answer.wait()
        return AiohttpClientMockResponse(method, url, json={})

    api.respond("post", "https://evo.test/message/", side_effect=_answer)
    send = hass.async_create_background_task(_send(hass, renamed), "send")
    try:
        async with asyncio.timeout(2):
            await sending.wait()
        hass.config_entries.async_remove_subentry(entry, family.subentry_id)
        async with asyncio.timeout(2):
            while hass.states.get(renamed):
                await asyncio.sleep(0.01)
        assert not send.done()
    finally:
        answer.set()
        await send
    await hass.async_block_till_done()

    assert _sent(api) == [(SEND_TEXT, _text(FAMILY_JID, "hi"))]
    assert _left_behind(hass, entry) == (set(), {"Evolution API (main)"})


async def _delete(hass, entry, subentry, renamed: bool, loaded: bool) -> None:
    """Delete a recipient, and leave the entry loaded."""
    if renamed:
        _rename_entity(hass)
        await hass.async_block_till_done()
    if not loaded:
        assert await hass.config_entries.async_unload(entry.entry_id)
    hass.config_entries.async_remove_subentry(entry, subentry.subentry_id)
    await hass.async_block_till_done()
    if not loaded:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


@pytest.mark.parametrize("loaded", [True, False], ids=["loaded", "unloaded"])
@pytest.mark.parametrize("renamed", [True, False], ids=["renamed", "original"])
async def test_delete_keeps_shared_device(
    hass, entry, family, caplog, renamed, loaded
) -> None:
    """A device that another integration uses too stays, with its entities."""
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    other_entry = MockConfigEntry(domain="template")
    other_entry.add_to_hass(hass)
    shared = devices.async_get_or_create(
        config_entry_id=other_entry.entry_id,
        identifiers={(DOMAIN, f"{entry.entry_id}_{family.subentry_id}")},
    )
    other = entities.async_get_or_create(
        "sensor", "template", "1", config_entry=other_entry, device_id=shared.id
    )

    await _delete(hass, entry, family, renamed, loaded)

    assert _left_behind(hass, entry) == (set(), {"Evolution API (main)"})
    assert entities.async_get(other.entity_id).device_id == shared.id
    assert devices.async_get(shared.id)
    assert "deprecated" not in caplog.text


# The case that is missing, an unloaded entry and the original entity ID, is
# up to Home Assistant. Version 2025.3 deletes the helper then.
@pytest.mark.parametrize(
    ("renamed", "loaded"),
    [
        pytest.param(True, True, id="renamed"),
        pytest.param(False, True, id="original"),
        pytest.param(True, False, id="renamed-unloaded"),
    ],
)
async def test_delete_keeps_helper_entity(
    hass, entry, family, caplog, renamed, loaded
) -> None:
    """A helper without a config entry outlives the device it was put on."""
    entities = er.async_get(hass)
    device_id = entities.async_get(FAMILY).device_id
    helper = entities.async_get_or_create("sensor", "template", "1", device_id=device_id)

    await _delete(hass, entry, family, renamed, loaded)

    assert _left_behind(hass, entry) == (set(), {"Evolution API (main)"})
    assert entities.async_get(helper.entity_id).device_id is None
    assert "deprecated" not in caplog.text
