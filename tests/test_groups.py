"""Tests for fetching and storing the groups list."""
from __future__ import annotations

import pytest
from custom_components.evolution_api.api import EvolutionApiError
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

DOMAIN = "evolution_api"
GROUPS = "sensor.evolution_api_main_groups"
GROUPS_TWO = "sensor.evolution_api_second_groups"
FAMILY = {"id": "111@g.us", "subject": "Family", "size": 4}
WORK = {"id": "222@g.us", "subject": "Work", "size": 9}
CLUB = {"id": "333@g.us", "subject": "Club", "size": 7}


def _listed(hass, entity_id: str) -> list[str]:
    return [group["name"] for group in hass.states.get(entity_id).attributes["groups"]]


async def _refresh(hass) -> None:
    await hass.services.async_call(DOMAIN, "refresh_groups", {}, blocking=True)
    await hass.async_block_till_done()


@pytest.fixture
def events(hass) -> list[dict]:
    """Collect the data of every groups event."""
    collected = []
    hass.bus.async_listen(
        f"{DOMAIN}_groups_updated", lambda event: collected.append(event.data)
    )
    return collected


async def test_refresh_groups_per_server(
    hass, api, entry, entry_two, setup_entry, hass_storage, events, caplog
) -> None:
    """Each server keeps its own list, and one failing does not stop the other."""
    await setup_entry(entry)
    await setup_entry(entry_two)
    api.respond("get", "https://evo.test/group/", json=[FAMILY, WORK])
    api.respond("get", "https://evo2.test/group/", json=[CLUB])

    await _refresh(hass)

    assert _listed(hass, GROUPS) == ["Family", "Work"]
    assert _listed(hass, GROUPS_TWO) == ["Club"]
    assert sorted(events, key=lambda data: data["count"]) == [
        {"entry_id": entry_two.entry_id, "count": 1},
        {"entry_id": entry.entry_id, "count": 2},
    ]
    for config_entry, groups in ((entry, [FAMILY, WORK]), (entry_two, [CLUB])):
        stored = hass_storage[f"{DOMAIN}_data_{config_entry.entry_id}"]["data"]
        assert stored["groups"] == groups
        assert stored["groups_count"] == len(groups)
        assert config_entry.runtime_data.storage.groups_owned is True

    api.respond("get", "https://evo.test/group/", status=500, text="broken")
    api.respond("get", "https://evo2.test/group/", json=[CLUB, WORK])
    caplog.clear()

    await _refresh(hass)

    assert _listed(hass, GROUPS) == ["Family", "Work"]
    assert _listed(hass, GROUPS_TWO) == ["Club", "Work"]
    assert "Failed to refresh groups for Evolution API (main)" in caplog.text

    api.respond("get", "https://evo2.test/group/", status=500, text="broken")

    with pytest.raises(EvolutionApiError):
        await _refresh(hass)

    assert _listed(hass, GROUPS_TWO) == ["Club", "Work"]


async def test_unexpected_reply_does_not_stop_other_servers(
    hass, api, entry, entry_two, setup_entry, caplog
) -> None:
    """A reply that is not JSON counts as a failure of that server only."""
    await setup_entry(entry)
    await setup_entry(entry_two)
    api.respond("get", "https://evo.test/group/", text="<html>")
    api.respond("get", "https://evo2.test/group/", json=[CLUB])

    await _refresh(hass)

    assert _listed(hass, GROUPS_TWO) == ["Club"]
    assert "Failed to refresh groups for Evolution API (main)" in caplog.text

    api.respond("get", "https://evo2.test/group/", status=500, text="broken")
    caplog.clear()

    # The first server's own error, not the second's.
    with pytest.raises(EvolutionApiError, match="could not be read"):
        await _refresh(hass)

    assert "Failed to refresh groups for Evolution API (main)" in caplog.text
    assert "Failed to refresh groups for Evolution API (second)" in caplog.text


async def test_refresh_button_updates_its_own_server(
    hass, api, entry, entry_two, setup_entry, events
) -> None:
    """The button refreshes one server and logs instead of raising."""
    await setup_entry(entry)
    await setup_entry(entry_two)
    press = {"entity_id": "button.evolution_api_second_refresh_groups"}
    api.respond("get", "https://evo2.test/group/", json=[CLUB])

    await hass.services.async_call("button", "press", press, blocking=True)
    await hass.async_block_till_done()

    assert hass.states.get(GROUPS).state == "0"
    assert _listed(hass, GROUPS_TWO) == ["Club"]
    assert events == [{"entry_id": entry_two.entry_id, "count": 1}]

    api.respond("get", "https://evo2.test/group/", status=500, text="broken")
    await hass.services.async_call("button", "press", press, blocking=True)

    assert _listed(hass, GROUPS_TWO) == ["Club"]


async def test_groups_from_older_version_are_shown(
    hass, api, entry, setup_entry, hass_storage
) -> None:
    """A list saved by 1.2.3 is shown after updating, without a request."""
    key = f"{DOMAIN}_data_{entry.entry_id}"
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": {
            "groups": [FAMILY, WORK],
            "groups_count": 2,
            "groups_last_updated": "2026-01-02T03:04:05+00:00",
            "connection_state": "unknown",
            "connection_last_updated": None,
            "instance_info": {},
        },
    }

    await setup_entry(entry)

    state = hass.states.get(GROUPS)
    assert state.state == "2"
    assert state.attributes["groups"] == [
        {"id": "111@g.us", "name": "Family", "participants": 4},
        {"id": "222@g.us", "name": "Work", "participants": 9},
    ]
    assert state.attributes["total_groups"] == 2
    assert state.attributes["last_updated"] == "2026-01-02T03:04:05+00:00"
    assert entry.runtime_data.storage.groups_owned is False

    api.respond("get", "https://evo.test/group/", json=[CLUB])
    await _refresh(hass)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert _listed(hass, GROUPS) == ["Club"]
    assert entry.runtime_data.storage.groups_owned is True


async def test_groups_of_replaced_server_are_not_stored(
    hass, api, entry, setup_entry, events
) -> None:
    """A list that arrives after the server settings changed is dropped."""
    await setup_entry(entry)

    async def _change_server(method, url, data):
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "server_url": "https://evo2.test"}
        )
        # The old server answers only after the reload.
        await hass.config_entries.async_reload(entry.entry_id)
        return AiohttpClientMockResponse(method, url, json=[FAMILY])

    api.respond("get", "https://evo.test/group/", side_effect=_change_server)

    await _refresh(hass)

    assert hass.states.get(GROUPS).state == "0"
    assert events == []


async def test_groups_refreshed_during_startup_are_shown(
    hass, api, starting_entry, first_answer, hass_storage
) -> None:
    """A refresh before the first status reply is shown once setup is done."""
    api.respond("get", "https://evo.test/group/", json=[FAMILY])

    await hass.services.async_call(DOMAIN, "refresh_groups", {}, blocking=True)

    first_answer.set()
    await hass.async_block_till_done()

    stored = hass_storage[f"{DOMAIN}_data_{starting_entry.entry_id}"]["data"]
    state = hass.states.get(GROUPS)
    assert state.state == "1"
    assert _listed(hass, GROUPS) == ["Family"]
    assert state.attributes["last_updated"] == stored["groups_last_updated"]
    assert stored["groups_last_updated"] is not None


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"instance_id": "other"}, id="instance"),
        pytest.param({"server_url": "https://evo2.test"}, id="server"),
    ],
)
async def test_groups_are_not_owned_after_settings_change(
    hass, api, entry, setup_entry, change
) -> None:
    """A list from the previous server or instance is shown but not owned."""
    await setup_entry(entry)
    for server in ("https://evo.test", "https://evo2.test"):
        api.respond("get", f"{server}/group/", json=[FAMILY])
    await _refresh(hass)
    assert entry.runtime_data.storage.groups_owned is True

    # Another API key still reaches the same instance.
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "api_key": "key-3"}
    )
    await hass.async_block_till_done()
    assert entry.runtime_data.storage.groups_owned is True

    hass.config_entries.async_update_entry(entry, data={**entry.data, **change})
    await hass.async_block_till_done()
    assert entry.runtime_data.storage.groups_owned is False
    assert hass.states.get(GROUPS).state == "1"

    await _refresh(hass)
    assert entry.runtime_data.storage.groups_owned is True


@pytest.mark.parametrize("source", ["action", "button"])
async def test_reply_that_is_not_a_list_keeps_groups(
    hass, api, entry, setup_entry, hass_storage, events, source
) -> None:
    """A reply that is not a list is a failure, not an empty list."""
    await setup_entry(entry)
    api.respond("get", "https://evo.test/group/", json=[FAMILY, WORK])
    await _refresh(hass)
    events.clear()
    api.respond("get", "https://evo.test/group/", json={"message": "no"})

    if source == "action":
        with pytest.raises(EvolutionApiError):
            await _refresh(hass)
    else:
        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": "button.evolution_api_main_refresh_groups"},
            blocking=True,
        )
        await hass.async_block_till_done()

    assert _listed(hass, GROUPS) == ["Family", "Work"]
    stored = hass_storage[f"{DOMAIN}_data_{entry.entry_id}"]["data"]
    assert stored["groups"] == [FAMILY, WORK]
    assert events == []
