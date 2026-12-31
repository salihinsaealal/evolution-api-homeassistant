"""Tests for a rejected API key and for changing the server settings."""
from __future__ import annotations

import asyncio
from datetime import timedelta
from types import MappingProxyType
from unittest.mock import patch

import aiohttp
import pytest
from custom_components.evolution_api.api import (
    EvolutionApiAuthError,
    EvolutionApiError,
)
from homeassistant.config_entries import (
    ConfigEntryDisabler,
    ConfigEntryState,
    ConfigSubentry,
)
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

from test_config_flow import _read
from test_init import ACTIONS

DOMAIN = "evolution_api"
CONNECTION = "sensor.evolution_api_main_connection_status"
STATUS = "https://evo.test/instance/"
SPEAKER = "media_player.evolution_api_main_voice_speaker"
FAMILY = "notify.whatsapp_family_group"

OPEN = {"json": {"instance": {"state": "open"}}}
CLOSED = {"json": {"instance": {"state": "close"}}}
NO_LICENSE = {"status": 503, "text": '{"code": "LICENSE_REQUIRED"}'}

# How Evolution API passes on that the host of a file refused access.
FILE_REFUSED = {
    "status": 401,
    "json": {
        "status": 401,
        "error": "Internal Server Error",
        "response": {"message": "Request failed with status code 401"},
    },
}
# A reply of Evolution API itself to a wrong key.
KEY_REFUSED = {
    "status": 401,
    "json": {
        "status": 401,
        "error": "Unauthorized",
        "response": {"message": "Unauthorized"},
    },
}

# Actions that accept an instance ID.
SENDS = {name: data for name, data in ACTIONS.items() if "target" in data}


def _add_recipient(hass, entry) -> None:
    hass.config_entries.async_add_subentry(
        entry,
        ConfigSubentry(
            data=MappingProxyType({"target": "120363000000000001@g.us", "kind": "group"}),
            subentry_type="recipient",
            title="Family group",
            unique_id="120363000000000001@g.us",
        ),
    )


def _flows(hass) -> list[tuple[str, str]]:
    """Return (source, entry ID) of the open dialogs of the integration."""
    return [
        (flow["context"]["source"], flow["context"].get("entry_id"))
        for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    ]


async def _poll(hass, minutes: int = 1) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61 * minutes))
    await hass.async_block_till_done()


def _reject_key(api) -> None:
    """Let every request to the first server fail with a 401."""
    api.respond("get", "https://evo.test/", **KEY_REFUSED)
    api.respond("post", "https://evo.test/", **KEY_REFUSED)


def _status_checks(api) -> list[str]:
    """Return the key used for each request for the connection state."""
    return [key for _, url, key, _ in api.requests if "/connectionState/" in url]


async def _open(hass, entry, source: str) -> dict:
    return await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": source, "entry_id": entry.entry_id},
        data=dict(entry.data) if source == "reauth" else None,
    )


async def _submit(hass, form, **user_input) -> dict:
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], user_input
    )
    await hass.async_block_till_done()
    return result


# ==================== Asking for a new key ====================


async def test_rejected_poll_asks_once_and_recovers(
    hass, api, entry, setup_entry
) -> None:
    """Rejected polls open one dialog, and polling goes on by itself."""
    await setup_entry(entry)
    api.respond("get", STATUS, status=401)

    await _poll(hass, 1)
    assert _flows(hass) == [("reauth", entry.entry_id)]
    assert hass.states.get(CONNECTION).state == "unavailable"
    await _poll(hass, 2)
    await _poll(hass, 3)
    assert _flows(hass) == [("reauth", entry.entry_id)]

    api.respond("get", STATUS, **OPEN)
    api.clear()
    await _poll(hass, 4)

    assert hass.states.get(CONNECTION).state == "open"
    # A reload would have polled once more.
    assert len(api.requests) == 1


async def test_rejected_first_poll_asks_for_key(hass, api, entry, setup_entry) -> None:
    """A key that is already wrong at startup is asked for, and setup succeeds."""
    api.respond("get", STATUS, status=401)

    await setup_entry(entry)

    assert entry.state is ConfigEntryState.LOADED
    assert _flows(hass) == [("reauth", entry.entry_id)]


@pytest.mark.parametrize(("action", "data"), ACTIONS.items(), ids=ACTIONS)
async def test_rejected_action_asks_for_key(
    hass, api, entry, setup_entry, action, data
) -> None:
    """Every action that is rejected asks for a new key and still fails."""
    await setup_entry(entry)
    _reject_key(api)

    with pytest.raises(EvolutionApiAuthError):
        await hass.services.async_call(DOMAIN, action, data, blocking=True)
    await hass.async_block_till_done()

    assert _flows(hass) == [("reauth", entry.entry_id)]


@pytest.mark.parametrize(("action", "data"), SENDS.items(), ids=SENDS)
async def test_rejected_other_instance_does_not_ask(
    hass, api, entry, setup_entry, action, data
) -> None:
    """The key may not cover another instance, so that is no reason to ask."""
    await setup_entry(entry)
    _reject_key(api)

    with pytest.raises(EvolutionApiAuthError):
        await hass.services.async_call(
            DOMAIN, action, {**data, "instance_id": "other"}, blocking=True
        )
    await hass.async_block_till_done()
    assert _flows(hass) == []
    assert _status_checks(api) == []

    with pytest.raises(EvolutionApiAuthError):
        await hass.services.async_call(
            DOMAIN, action, {**data, "instance_id": "main"}, blocking=True
        )
    await hass.async_block_till_done()
    assert _flows(hass) == [("reauth", entry.entry_id)]


@pytest.mark.parametrize(
    ("extra", "flows"), [({}, 1), ({"instance_id": "other"}, 0)], ids=["own", "other"]
)
async def test_rejected_voice_speaker(
    hass, api, entry, setup_entry, extra, flows
) -> None:
    """The voice speaker follows the same rule as the actions."""
    await setup_entry(entry)
    _reject_key(api)

    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": SPEAKER,
            "media_content_id": "https://files.test/a.mp3",
            "media_content_type": "music",
            "extra": {"target": "60123", **extra},
        },
        blocking=True,
    )
    await hass.async_block_till_done()

    assert len(_flows(hass)) == flows


async def test_rejected_notification_asks_for_key(
    hass, api, entry, setup_entry
) -> None:
    """A rejected message to a saved recipient asks for a new key."""
    await setup_entry(entry)
    _add_recipient(hass, entry)
    await hass.async_block_till_done()
    _reject_key(api)

    with pytest.raises(HomeAssistantError, match="rejected the API key"):
        await hass.services.async_call(
            "notify",
            "send_message",
            {"entity_id": FAMILY, "message": "hi"},
            blocking=True,
        )
    await hass.async_block_till_done()

    assert _flows(hass) == [("reauth", entry.entry_id)]


@pytest.mark.parametrize("button", ["refresh_groups", "refresh_connection"])
async def test_rejected_button_asks_for_key(
    hass, api, entry, setup_entry, button
) -> None:
    """The buttons ask for a new key too."""
    await setup_entry(entry)
    _reject_key(api)

    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": f"button.evolution_api_main_{button}"},
        blocking=True,
    )
    await hass.async_block_till_done()

    assert _flows(hass) == [("reauth", entry.entry_id)]


@pytest.mark.parametrize("action", ["send_audio", "send_sticker"])
async def test_refused_file_does_not_ask_for_key(
    hass, api, entry, setup_entry, action
) -> None:
    """The host of a file refusing access says nothing about the API key."""
    await setup_entry(entry)
    api.respond("post", "https://evo.test/message/", **FILE_REFUSED)

    with pytest.raises(EvolutionApiError, match="could not fetch the file") as raised:
        await hass.services.async_call(DOMAIN, action, ACTIONS[action], blocking=True)
    await hass.async_block_till_done()

    assert type(raised.value) is EvolutionApiError
    assert _flows(hass) == []
    assert hass.states.get(CONNECTION).state == "open"


async def test_rejected_action_with_good_key_does_not_ask(
    hass, api, entry, setup_entry
) -> None:
    """Only the status check decides whether the key is wrong."""
    await setup_entry(entry)
    api.respond("post", "https://evo.test/message/", **KEY_REFUSED)

    with pytest.raises(EvolutionApiAuthError):
        await hass.services.async_call(
            DOMAIN, "send_text", ACTIONS["send_text"], blocking=True
        )
    await hass.async_block_till_done()

    assert _status_checks(api) == ["key-1"]
    assert _flows(hass) == []
    assert hass.states.get(CONNECTION).state == "open"


@pytest.mark.parametrize(
    ("status", "flows"), [(OPEN, 0), (KEY_REFUSED, 1)], ids=["good-key", "bad-key"]
)
async def test_many_rejected_actions_check_the_key_rarely(
    hass, api, entry, setup_entry, status, flows
) -> None:
    """A burst of failing messages does not cause a burst of status checks."""
    await setup_entry(entry)
    api.respond("get", STATUS, **status)
    api.respond("post", "https://evo.test/message/", **KEY_REFUSED)

    results = await asyncio.gather(
        *(
            hass.services.async_call(
                DOMAIN, "send_text", ACTIONS["send_text"], blocking=True
            )
            for _ in range(20)
        ),
        return_exceptions=True,
    )
    await hass.async_block_till_done()
    assert [type(result) for result in results] == [EvolutionApiAuthError] * 20
    assert len(_status_checks(api)) == 1

    now = dt_util.utcnow()
    for seconds in (11, 22, 33):
        async_fire_time_changed(hass, now + timedelta(seconds=seconds))
        await hass.async_block_till_done()
    assert len(_status_checks(api)) <= 2
    assert len(_flows(hass)) == flows


async def _change_settings(hass, entry) -> None:
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "api_key": "key-new"}
    )


async def _remove(hass, entry) -> None:
    await hass.config_entries.async_remove(entry.entry_id)


async def _unload(hass, entry) -> None:
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("change", [_change_settings, _remove, _unload])
async def test_late_rejected_action_is_ignored(
    hass, api, entry, setup_entry, caplog, change
) -> None:
    """A message rejected after the entry changed does not check the old key."""
    await setup_entry(entry)

    async def _answer(method, url, data):
        await change(hass, entry)
        return AiohttpClientMockResponse(method, url, **KEY_REFUSED)

    api.respond("post", "https://evo.test/message/", side_effect=_answer)

    with pytest.raises(EvolutionApiAuthError):
        await hass.services.async_call(
            DOMAIN, "send_text", ACTIONS["send_text"], blocking=True
        )
    await hass.async_block_till_done()

    assert "key-1" not in _status_checks(api)
    assert _flows(hass) == []
    assert "UnknownEntry" not in caplog.text


async def test_late_rejected_action_during_setup_is_ignored(
    hass, api, starting_entry
) -> None:
    """The old key is not checked while the reload for a new one has to wait."""

    async def _answer(method, url, data):
        await _change_settings(hass, starting_entry)
        return AiohttpClientMockResponse(method, url, **KEY_REFUSED)

    api.respond("post", "https://evo.test/message/", side_effect=_answer)

    with pytest.raises(EvolutionApiAuthError):
        await hass.services.async_call(
            DOMAIN, "send_text", ACTIONS["send_text"], blocking=True
        )

    assert starting_entry.state is ConfigEntryState.SETUP_IN_PROGRESS
    assert _status_checks(api) == []


async def test_late_rejected_status_check_is_ignored(
    hass, api, entry, setup_entry
) -> None:
    """A status check that used the old key does not ask for another one."""
    await setup_entry(entry)

    async def _answer(method, url, data):
        if entry.data["api_key"] == "key-new":
            return AiohttpClientMockResponse(method, url, **OPEN)
        await _change_settings(hass, entry)
        return AiohttpClientMockResponse(method, url, **KEY_REFUSED)

    api.respond("get", STATUS, side_effect=_answer)
    await _poll(hass)

    assert _status_checks(api) == ["key-1", "key-new"]
    assert _flows(hass) == []


# ==================== Entering a new key ====================


async def test_reauth_saves_key_and_keeps_the_rest(
    hass, api, entry, setup_entry
) -> None:
    """The dialog asks only for the key, saves it and reloads once."""
    await setup_entry(entry)
    _add_recipient(hass, entry)
    await hass.async_block_till_done()
    before = dict(entry.data)
    form = await _open(hass, entry, "reauth")

    assert (form["type"], form["step_id"]) == ("form", "reauth_confirm")
    assert list(form["data_schema"].schema) == ["api_key"]
    assert form["description_placeholders"]["name"] == entry.title

    api.clear()
    result = await _submit(hass, form, api_key="key-new")

    assert (result["type"], result["reason"]) == ("abort", "reauth_successful")
    assert dict(entry.data) == {**before, "api_key": "key-new"}
    assert [item.title for item in entry.subentries.values()] == ["Family group"]
    assert entry.state is ConfigEntryState.LOADED
    # The check of the new key, then the first poll of a single reload.
    assert [request[:3] for request in api.requests] == [
        ("GET", "https://evo.test/instance/connectionState/main", "key-new")
    ] * 2
    assert _flows(hass) == []


async def test_reauth_accepts_key_while_disconnected(
    hass, api, entry, setup_entry
) -> None:
    """A key the server accepts is saved even if WhatsApp is disconnected."""
    await setup_entry(entry)
    api.respond("get", STATUS, **CLOSED)

    result = await _submit(hass, await _open(hass, entry, "reauth"), api_key="key-new")

    assert result["reason"] == "reauth_successful"
    assert entry.data["api_key"] == "key-new"


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        pytest.param({"status": 401}, "invalid_auth", id="bad-key"),
        pytest.param({"exc": aiohttp.ClientError()}, "cannot_connect", id="unreachable"),
        pytest.param({"status": 404}, "instance_not_found", id="no-instance"),
        pytest.param(NO_LICENSE, "license_required", id="no-license"),
        pytest.param({"json": []}, "cannot_connect", id="no-state"),
        pytest.param({"exc": RuntimeError()}, "unknown", id="unexpected"),
    ],
)
async def test_reauth_error(hass, api, entry, setup_entry, answer, error) -> None:
    """A key that cannot be confirmed is not saved, and can be corrected."""
    await setup_entry(entry)
    form = await _open(hass, entry, "reauth")
    api.respond("get", STATUS, **answer)

    result = await _submit(hass, form, api_key="key-new")

    assert result["type"] == "form"
    assert result["errors"] == {"base": error}
    assert error in _read("translations/en.json")["config"]["error"]
    assert entry.data["api_key"] == "key-1"

    api.respond("get", STATUS, **OPEN)
    result = await _submit(hass, result, api_key="key-new")
    assert result["reason"] == "reauth_successful"


async def test_adding_the_same_server_while_a_key_is_asked_for(
    hass, api, entry, setup_entry
) -> None:
    """The open dialog does not change the answer to adding a server twice."""
    await setup_entry(entry)
    _reject_key(api)
    await _poll(hass)
    assert _flows(hass) == [("reauth", entry.entry_id)]

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}, data=dict(entry.data)
    )

    assert result["reason"] == "already_configured"


# ==================== Changing the server ====================


async def test_reconfigure_changes_server_and_keeps_recipients(
    hass, api, entry, setup_entry
) -> None:
    """All settings can be changed. Recipients stay and there is one reload."""
    await setup_entry(entry)
    _add_recipient(hass, entry)
    await hass.async_block_till_done()
    form = await _open(hass, entry, "reconfigure")

    assert (form["type"], form["step_id"]) == ("form", "reconfigure")
    assert {str(key): key.default() for key in form["data_schema"].schema} == dict(
        entry.data
    )

    settings = {
        "server_url": "https://evo2.test",
        "instance_id": "second",
        "api_key": "key-2",
        "verify_ssl": False,
    }
    api.clear()
    result = await _submit(hass, form, **settings)

    assert (result["type"], result["reason"]) == ("abort", "reconfigure_successful")
    assert dict(entry.data) == settings
    assert entry.unique_id == "https://evo2.test_second"
    assert [item.title for item in entry.subentries.values()] == ["Family group"]
    assert [request[:3] for request in api.requests] == [
        ("GET", "https://evo2.test/instance/connectionState/second", "key-2")
    ] * 2

    api.clear()
    await hass.services.async_call(
        "notify", "send_message", {"entity_id": FAMILY, "message": "hi"}, blocking=True
    )
    assert [request[1] for request in api.requests] == [
        "https://evo2.test/message/sendText/second"
    ]


async def test_reconfigure_refuses_server_of_another_entry(
    hass, api, entry, entry_two, setup_entry
) -> None:
    """A server and instance can belong to only one entry."""
    await setup_entry(entry)
    await setup_entry(entry_two)
    before = dict(entry.data)

    result = await _submit(
        hass, await _open(hass, entry, "reconfigure"), **entry_two.data
    )

    assert (result["type"], result["reason"]) == ("abort", "already_configured")
    assert dict(entry.data) == before
    assert entry.unique_id == "https://evo.test_main"


async def test_reconfigure_refuses_server_another_entry_moved_to(
    hass, api, entry, entry_two, setup_entry
) -> None:
    """Up to 1.2.3 Configure kept the unique ID, so the settings are compared too."""
    await setup_entry(entry)
    await setup_entry(entry_two)
    hass.config_entries.async_update_entry(
        entry_two, data={**entry_two.data, "instance_id": "third"}
    )
    await hass.async_block_till_done()
    assert entry_two.unique_id == "https://evo2.test_second"

    result = await _submit(
        hass,
        await _open(hass, entry, "reconfigure"),
        **{**entry_two.data, "server_url": "https://evo2.test/"},
    )

    assert result["reason"] == "already_configured"


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        pytest.param({"status": 401}, "invalid_auth", id="bad-key"),
        pytest.param({"exc": aiohttp.ClientError()}, "cannot_connect", id="unreachable"),
        pytest.param({"status": 404}, "instance_not_found", id="no-instance"),
        pytest.param(CLOSED, "instance_not_connected", id="closed"),
        pytest.param(NO_LICENSE, "license_required", id="no-license"),
    ],
)
async def test_reconfigure_error(hass, api, entry, setup_entry, answer, error) -> None:
    """Settings that do not work are not saved. The form keeps what was typed."""
    await setup_entry(entry)
    before = dict(entry.data)
    form = await _open(hass, entry, "reconfigure")
    api.respond("get", STATUS, **answer)

    result = await _submit(hass, form, **{**before, "api_key": "key-new"})

    assert result["errors"] == {"base": error}
    shown = {str(key): key.default() for key in result["data_schema"].schema}
    assert shown == {**before, "api_key": "key-new"}
    assert dict(entry.data) == before


# ==================== Saving ====================


@pytest.mark.parametrize("source", ["reauth", "reconfigure"])
async def test_saving_unchanged_values(hass, api, entry, setup_entry, source) -> None:
    """Saving the same values keeps a loaded server running."""
    await setup_entry(entry)
    values = {"api_key": "key-1"} if source == "reauth" else dict(entry.data)

    result = await _submit(hass, await _open(hass, entry, source), **values)

    assert result["reason"] == f"{source}_successful"
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(CONNECTION).state == "open"


async def _fail_setup(hass, entry) -> None:
    await _set_up_with_error(hass, entry, RuntimeError)
    assert entry.state is ConfigEntryState.SETUP_ERROR


async def _retry_setup(hass, entry) -> None:
    await _set_up_with_error(hass, entry, ConfigEntryNotReady)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def _set_up_with_error(hass, entry, error) -> None:
    entry.add_to_hass(hass)
    with patch.object(
        hass.config_entries, "async_forward_entry_setups", side_effect=error
    ):
        assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _set_up_and_unload(hass, entry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


SAVES = pytest.mark.parametrize(
    ("source", "key"),
    [
        (source, key)
        for source in ("reauth", "reconfigure")
        for key in ("key-1", "key-new")
    ],
)


def _values(entry, source: str, key: str) -> dict:
    """Return what is typed into the form."""
    return {**(entry.data if source == "reconfigure" else {}), "api_key": key}


@SAVES
@pytest.mark.parametrize("prepare", [_fail_setup, _retry_setup, _set_up_and_unload])
async def test_saving_starts_a_server_that_is_not_loaded(
    hass, api, entry, prepare, source, key
) -> None:
    """Saving gets a server running that failed to load or was unloaded."""
    await prepare(hass, entry)
    form = await _open(hass, entry, source)
    api.clear()

    result = await _submit(hass, form, **_values(entry, source, key))

    assert result["reason"] == f"{source}_successful"
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(CONNECTION).state == "open"
    # The check of the settings, then the first poll of a single setup.
    assert _status_checks(api) == [key, key]


@SAVES
async def test_saving_leaves_a_disabled_server_disabled(
    hass, api, entry, setup_entry, source, key
) -> None:
    """The settings of a disabled server are saved for later."""
    await setup_entry(entry)
    await hass.config_entries.async_set_disabled_by(
        entry.entry_id, ConfigEntryDisabler.USER
    )
    form = await _open(hass, entry, source)
    api.clear()

    result = await _submit(hass, form, **_values(entry, source, key))

    assert result["reason"] == f"{source}_successful"
    assert entry.data["api_key"] == key
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert _status_checks(api) == [key]

    await hass.config_entries.async_set_disabled_by(entry.entry_id, None)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


@SAVES
async def test_saving_while_the_server_is_being_set_up(
    hass, api, starting_entry, first_answer, source, key
) -> None:
    """Settings saved during a slow startup are in use after it."""
    entry = starting_entry
    form = await _open(hass, entry, source)
    api.respond("get", STATUS, **OPEN)

    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], _values(entry, source, key)
    )
    assert result["reason"] == f"{source}_successful"
    assert entry.state is ConfigEntryState.SETUP_IN_PROGRESS

    first_answer.set()
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    # Only a changed key needs a reload.
    assert _status_checks(api) == ([key] if key == "key-1" else [key, key])
    api.clear()
    await hass.services.async_call(
        DOMAIN, "send_text", ACTIONS["send_text"], blocking=True
    )
    assert [request[2] for request in api.requests] == [key]


async def _configure(hass, entry, **changes) -> None:
    """Change settings on the Configure screen."""
    form = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {**entry.data, **changes}
    )
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()


async def test_configure_frees_the_old_instance(
    hass, entry, entry_two, setup_entry
) -> None:
    """An instance no longer used by one entry can be used by another."""
    await setup_entry(entry)
    await setup_entry(entry_two)
    freed = dict(entry_two.data)
    await _configure(hass, entry_two, instance_id="third")
    assert entry_two.unique_id == "https://evo2.test_third"

    result = await _submit(hass, await _open(hass, entry, "reconfigure"), **freed)

    assert result["reason"] == "reconfigure_successful"
    assert entry.unique_id == "https://evo2.test_second"


async def test_configure_to_an_instance_in_use(
    hass, entry, entry_two, setup_entry
) -> None:
    """Configure still allows this, but two entries never share a unique ID."""
    await setup_entry(entry)
    await setup_entry(entry_two)

    await _configure(hass, entry_two, **entry.data)

    assert dict(entry_two.data) == dict(entry.data)
    assert entry_two.unique_id == "https://evo2.test_second"
