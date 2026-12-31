"""Tests for the warnings about a lost connection."""
from __future__ import annotations

import asyncio
from datetime import timedelta

import aiohttp
import pytest
from custom_components.evolution_api.api import EvolutionApiAuthError
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

from test_config_flow import _read

DOMAIN = "evolution_api"

OPEN = {"json": {"instance": {"state": "open"}}}
CLOSED = {"json": {"instance": {"state": "close"}}}
CONNECTION = "sensor.evolution_api_main_connection_status"
UNREACHABLE = {"exc": aiohttp.ClientConnectionError()}
REJECTED = {"status": 401}


class _HtmlResponse(AiohttpClientMockResponse):
    """A page, such as the login page of a proxy."""

    async def json(self, *args, **kwargs):
        raise aiohttp.ContentTypeError(None, ())


async def _html(method, url, data):
    return _HtmlResponse(method, url, text="<html>Log in</html>")


def _issues(hass) -> set[str]:
    """Return the IDs of the warnings the integration shows."""
    return {
        issue_id
        for (domain, issue_id), issue in ir.async_get(hass).issues.items()
        if domain == DOMAIN and issue.active
    }


@pytest.fixture
def poll(hass, api, freezer):
    """Return a helper that lets the next polls get the given answers."""

    async def _poll(*answers: dict, seconds: int = 61) -> None:
        for answer in answers:
            api.respond("get", "https://evo.test/instance/", **answer)
            api.clear()
            freezer.tick(seconds)
            # The timer is aimed at most a second late, so look a bit ahead.
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=2))
            await hass.async_block_till_done()
            assert len(api.requests) == 1

    return _poll


@pytest.mark.parametrize(
    ("answer", "cause"),
    [(CLOSED, "disconnected"), (UNREACHABLE, "unreachable")],
    ids=["disconnected", "unreachable"],
)
async def test_third_bad_poll_warns(
    hass, entry, setup_entry, poll, answer, cause
) -> None:
    """Two bad polls stay quiet, the third warns, and a good one clears it."""
    await setup_entry(entry)

    await poll(answer, answer)
    assert _issues(hass) == set()

    await poll(answer)
    assert _issues(hass) == {f"{cause}_{entry.entry_id}"}
    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"{cause}_{entry.entry_id}")
    assert issue.severity is ir.IssueSeverity.WARNING
    assert not issue.is_fixable
    assert not issue.is_persistent
    assert issue.translation_placeholders == {"name": entry.title}
    text = _read("translations/en.json")["issues"][issue.translation_key]
    assert "{name}" in text["title"] + text["description"]

    await poll(OPEN)
    assert _issues(hass) == set()

    await poll(answer, answer)
    assert _issues(hass) == set()


@pytest.mark.parametrize(
    ("answer", "sensor"),
    [
        # What the sensor shows for these is the same as in 1.2.3.
        pytest.param({"side_effect": _html}, "unknown", id="login-page"),
        pytest.param({"json": {}}, "unknown", id="no-instance"),
        pytest.param({"json": {"instance": {}}}, "unknown", id="no-state"),
        pytest.param({"json": {"instance": {"state": None}}}, "unknown", id="null-state"),
        pytest.param({"json": []}, "unavailable", id="list"),
        pytest.param({"json": {"instance": None}}, "unavailable", id="null-instance"),
    ],
)
async def test_reply_without_state(
    hass, entry, setup_entry, poll, caplog, answer, sensor
) -> None:
    """A reply without a state does not mean that WhatsApp is disconnected."""
    await setup_entry(entry)

    await poll(answer, answer)
    assert _issues(hass) == set()
    await poll(answer)

    assert _issues(hass) == {f"unreachable_{entry.entry_id}"}
    assert hass.states.get(CONNECTION).state == sensor
    assert "AttributeError" not in caplog.text


async def test_short_interruptions_stay_quiet(hass, entry, setup_entry, poll) -> None:
    """The bad polls have to come in a row."""
    await setup_entry(entry)

    await poll(CLOSED, CLOSED, OPEN, CLOSED, CLOSED, OPEN, UNREACHABLE, UNREACHABLE)

    assert _issues(hass) == set()


async def test_other_cause_replaces_warning(hass, entry, setup_entry, poll) -> None:
    """Only the warning about the present cause is shown."""
    await setup_entry(entry)

    await poll(CLOSED, CLOSED, CLOSED, UNREACHABLE)
    assert _issues(hass) == {f"unreachable_{entry.entry_id}"}

    await poll(CLOSED)
    assert _issues(hass) == {f"disconnected_{entry.entry_id}"}


async def test_rejected_key_does_not_warn(hass, entry, setup_entry, poll) -> None:
    """A rejected key has its own prompt and replaces a warning."""
    await setup_entry(entry)

    await poll(REJECTED, REJECTED, REJECTED, REJECTED)
    assert _issues(hass) == set()

    await poll(CLOSED, CLOSED, REJECTED, CLOSED)
    assert _issues(hass) == set()

    await poll(UNREACHABLE, UNREACHABLE)
    assert _issues(hass) == {f"unreachable_{entry.entry_id}"}
    await poll(REJECTED)
    assert _issues(hass) == set()


@pytest.mark.parametrize("action", ["async_remove", "async_unload"])
async def test_warning_goes_with_the_server(
    hass, entry, setup_entry, poll, action
) -> None:
    """Removing or unloading the server clears its warning."""
    await setup_entry(entry)
    await poll(CLOSED, CLOSED, CLOSED)
    assert _issues(hass)

    await getattr(hass.config_entries, action)(entry.entry_id)
    await hass.async_block_till_done()

    assert _issues(hass) == set()


async def test_late_answer_does_not_warn_after_removal(
    hass, api, entry, setup_entry, poll
) -> None:
    """A status that arrives after the server was removed is ignored."""
    await setup_entry(entry)
    await poll(CLOSED, CLOSED)
    polling = asyncio.Event()
    answer = asyncio.Event()

    async def _answer(method, url, data):
        # The button asks for the state itself, and then has it polled.
        if len(api.requests) == 2:
            polling.set()
            await answer.wait()
        return AiohttpClientMockResponse(method, url, **CLOSED)

    api.respond("get", "https://evo.test/instance/", side_effect=_answer)
    api.clear()
    press = hass.async_create_task(
        hass.services.async_call(
            "button",
            "press",
            {"entity_id": "button.evolution_api_main_refresh_connection"},
            blocking=True,
        )
    )
    async with asyncio.timeout(5):
        await polling.wait()
    await hass.config_entries.async_remove(entry.entry_id)
    answer.set()
    await press
    await hass.async_block_till_done()

    assert _issues(hass) == set()


async def test_warnings_are_kept_per_server(
    hass, entry, entry_two, setup_entry, api, freezer
) -> None:
    """A server that is down does not affect the other one."""
    await setup_entry(entry)
    await setup_entry(entry_two)
    api.respond("get", "https://evo.test/instance/", **CLOSED)

    for _ in range(3):
        freezer.tick(61)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

    assert _issues(hass) == {f"disconnected_{entry.entry_id}"}


async def _send_rejected(hass, api) -> None:
    """Send a message the server answers with 401, which asks for a poll."""
    api.respond("post", "https://evo.test/message/", **REJECTED)
    with pytest.raises(EvolutionApiAuthError):
        await hass.services.async_call(
            DOMAIN, "send_text", {"target": "60123", "message": "hi"}, blocking=True
        )
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_extra_polls_do_not_bring_the_warning_sooner(
    hass, api, entry, setup_entry, poll, freezer
) -> None:
    """A warning needs two minutes of trouble, not only three bad polls."""
    await setup_entry(entry)
    api.respond("get", "https://evo.test/instance/", **CLOSED)

    for _ in range(4):
        api.clear()
        await _send_rejected(hass, api)
        assert [url for _, url, _, _ in api.requests if "connectionState" in url]
        # Beyond the pause between two requested polls.
        freezer.tick(11)
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert _issues(hass) == set()

    await poll(CLOSED)
    assert _issues(hass) == set()
    await poll(CLOSED)
    assert _issues(hass) == {f"disconnected_{entry.entry_id}"}


async def test_early_timer_still_warns_on_third_poll(
    hass, entry, setup_entry, poll, freezer
) -> None:
    """Polls that fire a little early do not delay the warning."""
    await setup_entry(entry)

    await poll(CLOSED, seconds=61)
    await poll(CLOSED, CLOSED, seconds=59)

    assert _issues(hass) == {f"disconnected_{entry.entry_id}"}


@pytest.mark.parametrize(
    "action", ["async_unload", "async_reload", "async_remove"]
)
async def test_unanswered_key_check_does_not_delay(
    hass, api, entry, setup_entry, caplog, action
) -> None:
    """The poll after a rejected send does not hold up the server entry."""
    await setup_entry(entry)
    polling = asyncio.Event()
    never = asyncio.Event()

    async def _answer(method, url, data):
        if not polling.is_set():
            polling.set()
            await never.wait()
        return AiohttpClientMockResponse(method, url, **OPEN)

    api.respond("get", "https://evo.test/instance/", side_effect=_answer)
    api.respond("post", "https://evo.test/message/", **REJECTED)
    with pytest.raises(EvolutionApiAuthError):
        await hass.services.async_call(
            DOMAIN, "send_text", {"target": "60123", "message": "hi"}, blocking=True
        )
    async with asyncio.timeout(5):
        await polling.wait()

    async with asyncio.timeout(5):
        assert await getattr(hass.config_entries, action)(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert "did not complete in time" not in caplog.text
