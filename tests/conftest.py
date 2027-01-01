"""Shared fixtures for the Evolution API tests."""
from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator
from typing import Any

import pytest

# The test harness ships its own custom_components package. Importing ours
# first makes Home Assistant load the integration from this repository.
import custom_components  # noqa: F401
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

SERVERS = ("https://evo.test", "https://evo2.test")


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Let Home Assistant load the integration under test."""


@pytest.fixture(autouse=True)
def allow_test_folder(hass, tmp_path):
    """Let files be sent from the folder of the test.

    Home Assistant only allows its www and media folders by default.
    """
    hass.config.allowlist_external_dirs = {str(tmp_path.resolve())}


def _make_entry(server_url: str, instance_id: str, api_key: str) -> MockConfigEntry:
    return MockConfigEntry(
        domain="evolution_api",
        title=f"Evolution API ({instance_id})",
        unique_id=f"{server_url}_{instance_id}",
        data={
            "server_url": server_url,
            "instance_id": instance_id,
            "api_key": api_key,
            "verify_ssl": True,
        },
    )


@pytest.fixture
def entry() -> MockConfigEntry:
    """Return the first configured instance."""
    return _make_entry("https://evo.test", "main", "key-1")


@pytest.fixture
def entry_two() -> MockConfigEntry:
    """Return a second instance on another server."""
    return _make_entry("https://evo2.test", "second", "key-2")


class FakeApi:
    """A stand-in Evolution API server that records every request."""

    def __init__(self, aioclient_mock) -> None:
        self._mock = aioclient_mock
        self._seen = 0
        for server in SERVERS:
            base = re.escape(server)
            aioclient_mock.get(
                re.compile(rf"^{base}/instance/connectionState/"),
                json={"instance": {"state": "open"}},
            )
            aioclient_mock.get(
                re.compile(rf"^{base}/group/fetchAllGroups/"), json=[]
            )
            aioclient_mock.post(re.compile(rf"^{base}/"), json={})

    def respond(self, method: str, url_prefix: str, **response: Any) -> None:
        """Answer requests below url_prefix differently from now on."""
        self._mock.request(method, re.compile(f"^{re.escape(url_prefix)}"), **response)
        # The first match wins, so the newest answer goes first.
        self._mock._mocks.insert(0, self._mock._mocks.pop())

    def clear(self) -> None:
        """Forget the requests made so far."""
        self._seen = len(self._mock.mock_calls)

    @property
    def requests(self) -> list[tuple[str, str, str, Any]]:
        """Return (method, url, apikey, body) for each request since clear()."""
        return [
            (method.upper(), str(url), headers["apikey"], body)
            for method, url, body, headers in self._mock.mock_calls[self._seen :]
        ]


@pytest.fixture
def api(aioclient_mock) -> FakeApi:
    """Return the fake server."""
    return FakeApi(aioclient_mock)


@pytest.fixture
def setup_entry(hass, api):
    """Return a helper that sets up a config entry."""

    async def _setup(config_entry: MockConfigEntry) -> MockConfigEntry:
        config_entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
        api.clear()
        return config_entry

    return _setup


@pytest.fixture
def first_answer() -> asyncio.Event:
    """Set this to let the server answer the first poll of starting_entry."""
    return asyncio.Event()


@pytest.fixture
async def starting_entry(hass, api, entry, first_answer) -> AsyncIterator[MockConfigEntry]:
    """Return the first entry while its first poll is still unanswered."""
    polling = asyncio.Event()

    async def _poll(method, url, data):
        polling.set()
        await first_answer.wait()
        return AiohttpClientMockResponse(
            method, url, json={"instance": {"state": "open"}}
        )

    api.respond("get", "https://evo.test/instance/", side_effect=_poll)
    entry.add_to_hass(hass)
    setup = hass.async_create_task(hass.config_entries.async_setup(entry.entry_id))
    await polling.wait()
    api.clear()

    yield entry

    first_answer.set()
    assert await setup
    await hass.async_block_till_done()
