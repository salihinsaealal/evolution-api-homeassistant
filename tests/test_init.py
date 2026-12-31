"""Tests for setup, choosing the server, and entities."""
from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import patch

import aiohttp
import pytest
from custom_components.evolution_api.api import EvolutionApiError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

DOMAIN = "evolution_api"
CONNECTION = "sensor.evolution_api_main_connection_status"

ACTIONS = {
    "send_text": {"target": "60123", "message": "hi"},
    "send_media": {
        "target": "60123",
        "media_url": "https://files.test/a.png",
        "media_type": "image",
    },
    "send_audio": {"target": "60123", "audio_url": "https://files.test/a.mp3"},
    "send_sticker": {"target": "60123", "sticker_url": "https://files.test/a.webp"},
    "send_location": {"target": "60123", "latitude": 3.1, "longitude": 101.6},
    "send_contact": {
        "target": "60123",
        "contact_name": "Ali",
        "contact_phone": "60456",
    },
    "send_reaction": {"target": "60123", "message_id": "ABC", "reaction": "x"},
    "send_poll": {"target": "60123", "poll_name": "Lunch?", "poll_options": "A, B"},
    "check_number": {"phone_number": "60123"},
    "refresh_groups": {},
}


async def _send_text(hass) -> None:
    await hass.services.async_call(
        DOMAIN, "send_text", ACTIONS["send_text"], blocking=True
    )


@pytest.mark.parametrize(("action", "data"), ACTIONS.items(), ids=ACTIONS)
async def test_actions_registered_without_loaded_entry(hass, action, data) -> None:
    """Actions exist without a loaded server and say why they cannot run."""
    assert await async_setup_component(hass, DOMAIN, {})

    assert hass.services.has_service(DOMAIN, action)
    with pytest.raises(ServiceValidationError, match="No Evolution API server"):
        await hass.services.async_call(DOMAIN, action, data, blocking=True)


async def test_actions_stay_registered_after_unload(hass, entry, setup_entry) -> None:
    """Unloading the only server keeps the actions."""
    await setup_entry(entry)

    assert await hass.config_entries.async_unload(entry.entry_id)

    assert set(hass.services.async_services()[DOMAIN]) == set(ACTIONS)
    with pytest.raises(ServiceValidationError, match="No Evolution API server"):
        await _send_text(hass)


async def test_target_uses_first_entry_after_it_reloads(
    hass, api, entry, entry_two, setup_entry
) -> None:
    """Reloading the first server does not move messages to the second."""
    await setup_entry(entry)
    await setup_entry(entry_two)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    api.clear()

    await _send_text(hass)

    assert [request[:3] for request in api.requests] == [
        ("POST", "https://evo.test/message/sendText/main", "key-1")
    ]


async def test_target_skips_unloaded_first_entry(
    hass, api, entry, entry_two, setup_entry
) -> None:
    """Messages go to the second server while the first is unloaded."""
    await setup_entry(entry)
    await setup_entry(entry_two)
    assert await hass.config_entries.async_unload(entry.entry_id)

    await _send_text(hass)

    assert [request[:3] for request in api.requests] == [
        ("POST", "https://evo2.test/message/sendText/second", "key-2")
    ]


async def test_sends_while_first_poll_is_unanswered(hass, api, starting_entry) -> None:
    """A slow status reply during startup does not hold back messages."""
    assert starting_entry.state is ConfigEntryState.SETUP_IN_PROGRESS

    await _send_text(hass)

    assert [request[1] for request in api.requests] == [
        "https://evo.test/message/sendText/main"
    ]


async def test_other_platforms_do_not_wait_for_first_poll(
    hass, api, starting_entry
) -> None:
    """The buttons and the voice speaker work while the server is slow."""
    expected = {
        "button.evolution_api_main_refresh_groups",
        "button.evolution_api_main_refresh_connection",
        "media_player.evolution_api_main_voice_speaker",
    }
    async with asyncio.timeout(2):
        while not expected <= set(hass.states.async_entity_ids()):
            await asyncio.sleep(0.01)
    assert starting_entry.state is ConfigEntryState.SETUP_IN_PROGRESS

    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": "media_player.evolution_api_main_voice_speaker",
            "media_content_id": "https://files.test/a.mp3",
            "media_content_type": "music",
            "extra": {"target": "60123"},
        },
        blocking=True,
    )

    assert [request[1] for request in api.requests] == [
        "https://evo.test/message/sendWhatsAppAudio/main"
    ]


async def test_failed_setup_does_not_leave_old_server_in_use(
    hass, api, entry, setup_entry
) -> None:
    """What a failed setup leaves behind is not used by the next attempt."""
    entry.add_to_hass(hass)
    with patch.object(
        hass.config_entries, "async_forward_entry_setups", side_effect=RuntimeError
    ):
        assert not await hass.config_entries.async_setup(entry.entry_id)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "server_url": "https://evo2.test"}
    )
    loading = asyncio.Event()
    proceed = asyncio.Event()

    async def _load(self):
        loading.set()
        await proceed.wait()

    with patch("homeassistant.helpers.storage.Store.async_load", _load):
        setup = hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
        await loading.wait()
        api.clear()
        with pytest.raises(ServiceValidationError, match="No Evolution API server"):
            await _send_text(hass)
        proceed.set()
        assert await setup
    await hass.async_block_till_done()

    assert "https://evo.test/message/sendText/main" not in [
        request[1] for request in api.requests
    ]


async def test_loads_when_server_unreachable(hass, api, entry, setup_entry) -> None:
    """An unreachable server does not stop setup, and recovers by itself."""
    api.respond("get", "https://evo.test/", exc=aiohttp.ClientConnectionError())
    await setup_entry(entry)

    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(CONNECTION).state == "unavailable"

    api.respond("get", "https://evo.test/", json={"instance": {"state": "open"}})
    await _send_text(hass)
    assert [request[1] for request in api.requests] == [
        "https://evo.test/message/sendText/main"
    ]

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    await hass.async_block_till_done()
    assert hass.states.get(CONNECTION).state == "open"


async def test_changed_settings_are_used(hass, api, entry, setup_entry) -> None:
    """Changing the server settings reloads the entry."""
    await setup_entry(entry)

    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "server_url": "https://evo2.test"}
    )
    await hass.async_block_till_done()
    api.clear()
    await _send_text(hass)

    assert [request[1] for request in api.requests] == [
        "https://evo2.test/message/sendText/main"
    ]


async def test_refresh_connection_updates_sensor(hass, api, entry, setup_entry) -> None:
    """The button announces the state and updates the sensor at once."""
    await setup_entry(entry)
    events = []
    hass.bus.async_listen(f"{DOMAIN}_connection_updated", events.append)
    api.respond("get", "https://evo.test/", json={"instance": {"state": "close"}})

    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": "button.evolution_api_main_refresh_connection"},
        blocking=True,
    )
    await hass.async_block_till_done()

    assert [event.data for event in events] == [
        {"entry_id": entry.entry_id, "state": "close"}
    ]
    assert hass.states.get(CONNECTION).state == "close"


async def test_default_names_and_entity_ids(hass, entry, setup_entry) -> None:
    """A fresh install gets the same device, names and entity IDs as 1.2.3."""
    await setup_entry(entry)

    items = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert {
        item.entity_id: (
            item.unique_id.removeprefix(f"{entry.entry_id}_"),
            hass.states.get(item.entity_id).name,
        )
        for item in items
    } == {
        "sensor.evolution_api_main_connection_status": (
            "connection_status",
            "Evolution API (main) Connection Status",
        ),
        "sensor.evolution_api_main_groups": (
            "groups_count",
            "Evolution API (main) Groups",
        ),
        "button.evolution_api_main_refresh_groups": (
            "refresh_groups",
            "Evolution API (main) Refresh Groups",
        ),
        "button.evolution_api_main_refresh_connection": (
            "refresh_connection",
            "Evolution API (main) Refresh Connection",
        ),
        "media_player.evolution_api_main_voice_speaker": (
            "mediaplayer",
            "Evolution API (main) Voice Speaker",
        ),
    }

    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert device.identifiers == {(DOMAIN, entry.entry_id)}
    assert device.name == "Evolution API (main)"
    assert device.manufacturer == "Evolution API"
    assert device.model == "WhatsApp Instance"
    assert device.configuration_url == "https://evo.test"


async def test_connection_sensor_attributes(hass, api, entry, setup_entry) -> None:
    """The connection sensor keeps its attributes."""
    api.respond(
        "get",
        "https://evo.test/instance/",
        json={
            "instance": {
                "state": "OPEN",
                "owner": "owner-id",
                "profileName": "Office",
                "profilePictureUrl": "https://files.test/p.png",
            }
        },
    )
    await setup_entry(entry)

    state = hass.states.get(CONNECTION)
    assert state.state == "open"
    assert state.attributes == {
        "instance_id": "main",
        "server_url": "https://evo.test",
        "owner": "owner-id",
        "profile_name": "Office",
        "profile_picture": "https://files.test/p.png",
        "icon": "mdi:whatsapp",
        "friendly_name": "Evolution API (main) Connection Status",
    }


async def test_voice_speaker_without_target_sends_nothing(
    hass, api, entry, setup_entry, caplog
) -> None:
    """A missing extra.target is logged and does not raise."""
    await setup_entry(entry)

    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": "media_player.evolution_api_main_voice_speaker",
            "media_content_id": "https://files.test/a.mp3",
            "media_content_type": "music",
        },
        blocking=True,
    )

    assert api.requests == []
    assert "Missing 'target'" in caplog.text


async def test_unresolved_media_raises_value_error(
    hass, api, entry, setup_entry, tmp_path
) -> None:
    """A file that cannot be read raises ValueError and sends nothing."""
    await setup_entry(entry)

    with pytest.raises(ValueError, match="Could not resolve audio"):
        await hass.services.async_call(
            DOMAIN,
            "send_audio",
            {"target": "60123", "audio_url": str(tmp_path / "missing.mp3")},
            blocking=True,
        )

    assert api.requests == []


async def test_group_fetch_timeout(hass, api, entry, setup_entry) -> None:
    """Fetching groups may take 120 s; other calls 30 s."""
    await setup_entry(entry)
    limits = {}
    real_timeout = asyncio.timeout

    with patch("asyncio.timeout", side_effect=real_timeout) as timeout:
        # The newest limit when a request starts is the one it runs under.
        async def _record(method, url, data):
            limits[url.path] = timeout.call_args.args[0]
            raise aiohttp.ClientConnectionError

        api.respond("get", "https://evo.test/group/", side_effect=_record)
        api.respond("post", "https://evo.test/message/", side_effect=_record)
        for action in ("refresh_groups", "send_text"):
            with pytest.raises(EvolutionApiError):
                await hass.services.async_call(
                    DOMAIN, action, ACTIONS[action], blocking=True
                )

    assert limits == {
        "/group/fetchAllGroups/main": 120,
        "/message/sendText/main": 30,
    }


@pytest.mark.parametrize(
    "action",
    [
        "send_text",
        "send_media",
        "send_audio",
        "send_sticker",
        "send_location",
        "send_poll",
    ],
)
async def test_delay_extends_the_timeout(
    hass, aioclient_mock, api, entry, setup_entry, action
) -> None:
    """The server answers after the delay, so that comes on top of the 30 s."""
    limits = []
    match_request = aioclient_mock.match_request
    real_timeout = asyncio.timeout

    with patch("asyncio.timeout", side_effect=real_timeout) as timeout:

        async def _record(method, url, **kwargs):
            if "/message/" in str(url):
                limits.append((timeout.call_args.args[0], kwargs.get("timeout")))
            return await match_request(method, url, **kwargs)

        with patch.object(aioclient_mock, "match_request", _record):
            await setup_entry(entry)
            await hass.services.async_call(
                DOMAIN, action, {**ACTIONS[action], "delay": 400500}, blocking=True
            )

    ((limit, session_limit),) = limits
    assert limit == 430.5
    # Without a limit of its own, a request ends after the five minutes of
    # the HTTP library.
    assert session_limit is not None
    assert session_limit.total is None
