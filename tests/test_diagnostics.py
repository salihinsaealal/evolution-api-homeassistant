"""Tests for the diagnostics download."""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from types import MappingProxyType
from unittest.mock import patch

import aiohttp
import pytest
from freezegun import freeze_time
from homeassistant.config_entries import (
    ConfigEntryDisabler,
    ConfigEntryState,
    ConfigSubentry,
)
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

DOMAIN = "evolution_api"
MANIFEST = (
    Path(__file__).parent.parent / "custom_components" / DOMAIN / "manifest.json"
)
STATUS = "https://evo.secret-host.test/instance/"
GROUPS = "https://evo.secret-host.test/group/"

SERVER_URL = "https://evo.secret-host.test"
INSTANCE = "zanzibar-instance"
API_KEY = "SECRETKEY-8f3a91"
PHONE = "60198765432"
JID = "120363999888777666@g.us"
GROUP_NAME = "Quokka Family"
PERSON_NAME = "Aunt Perpetua"
PROFILE_NAME = "Barnaby Profile"
ERROR_TEXT = "walrus-error-text"

PRIVATE = (
    API_KEY,
    "secret-host",
    INSTANCE,
    PHONE,
    "120363999888777666",
    GROUP_NAME,
    PERSON_NAME,
    PROFILE_NAME,
    ERROR_TEXT,
)

INSTANCE_REPLY = {
    "instance": {
        "instanceName": INSTANCE,
        "state": "open",
        "owner": f"{PHONE}@s.whatsapp.net",
        "profileName": PROFILE_NAME,
    }
}


def _recipient(hass, entry, title: str, target: str, kind: str) -> None:
    hass.config_entries.async_add_subentry(
        entry,
        ConfigSubentry(
            data=MappingProxyType({"target": target, "kind": kind}),
            subentry_type="recipient",
            title=title,
            unique_id=target,
        ),
    )


@pytest.fixture
def private_entry(hass, api) -> MockConfigEntry:
    """Return an added entry full of things nobody else should see."""
    api.respond("get", STATUS, json=INSTANCE_REPLY)
    api.respond("get", GROUPS, json=[{"id": JID, "subject": GROUP_NAME}])
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=f"Evolution API ({INSTANCE})",
        unique_id=f"{SERVER_URL}_{INSTANCE}",
        data={
            "server_url": SERVER_URL,
            "instance_id": INSTANCE,
            "api_key": API_KEY,
            "verify_ssl": False,
        },
    )
    entry.add_to_hass(hass)
    _recipient(hass, entry, GROUP_NAME, JID, "group")
    _recipient(hass, entry, PERSON_NAME, PHONE, "person")
    return entry


async def _setup(hass, entry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await hass.services.async_call(DOMAIN, "refresh_groups", {}, blocking=True)


@pytest.fixture
def download(hass, hass_client, private_entry):
    """Return a helper that downloads the diagnostics like the frontend does."""

    async def _download() -> dict:
        assert await async_setup_component(hass, "diagnostics", {})
        client = await hass_client()
        response = await client.get(
            f"/api/diagnostics/config_entry/{private_entry.entry_id}"
        )
        assert response.status == 200
        text = await response.text()
        for value in PRIVATE:
            assert value not in text
        return json.loads(text)["data"]

    return _download


def _expected(data: dict, **changes) -> dict:
    return {
        "integration_version": data["integration_version"],
        "verify_ssl": False,
        "connection_state": "open",
        "last_update_success": True,
        "groups_count": 1,
        "recipients": {"person": 1, "group": 1},
    } | changes


def _version() -> str:
    return json.loads(MANIFEST.read_text())["version"]


async def test_download(hass, private_entry, download) -> None:
    """Only the listed facts are in the file, and nothing about who or where."""
    await _setup(hass, private_entry)

    data = await download()

    assert data == _expected(data)
    assert data["integration_version"] == _version()


@pytest.mark.parametrize(
    ("state", "shown"),
    [
        ("connecting", "connecting"),
        ("close", "close"),
        ("OPEN", "open"),
        (f"refused for {PHONE}", "other"),
        (None, "other"),
    ],
)
async def test_connection_state_is_a_known_one(
    hass, api, private_entry, download, state, shown
) -> None:
    """Whatever else the server says is not repeated."""
    api.respond("get", STATUS, json={"instance": {"state": state}})
    await _setup(hass, private_entry)

    data = await download()

    assert data == _expected(data, connection_state=shown)


async def test_failed_poll(hass, api, private_entry, download) -> None:
    """After a failed poll the state is unknown, and the error is left out."""
    await _setup(hass, private_entry)
    api.respond("get", STATUS, exc=aiohttp.ClientError(ERROR_TEXT))
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    await hass.async_block_till_done()

    data = await download()

    assert data == _expected(data, connection_state=None, last_update_success=False)


async def test_active_warning(hass, api, private_entry, download) -> None:
    """Newer Home Assistant versions list the warning, but not who it is about."""
    await _setup(hass, private_entry)
    api.respond("get", STATUS, json={"instance": {"state": "close"}})
    # Not the freezer fixture: Home Assistant 2025.3 cannot build the download
    # while the clock is frozen.
    with freeze_time() as frozen:
        for _ in range(3):
            frozen.tick(61)
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=2))
            await hass.async_block_till_done()
    issue_id = f"disconnected_{private_entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id)

    data = await download()

    assert data == _expected(data, connection_state="close")


@pytest.mark.parametrize("case", ["disabled", "unloaded", "setup_retry"])
async def test_not_loaded(hass, api, private_entry, download, case) -> None:
    """A server that is not loaded can still be diagnosed."""
    if case == "disabled":
        await hass.config_entries.async_set_disabled_by(
            private_entry.entry_id, ConfigEntryDisabler.USER
        )
    elif case == "unloaded":
        await _setup(hass, private_entry)
        assert await hass.config_entries.async_unload(private_entry.entry_id)
    elif case == "setup_retry":
        # Fails after the runtime data was put in place.
        with patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            side_effect=ConfigEntryNotReady(ERROR_TEXT),
        ):
            assert not await hass.config_entries.async_setup(private_entry.entry_id)
        assert private_entry.state is ConfigEntryState.SETUP_RETRY

    data = await download()

    assert data == _expected(
        data, connection_state=None, last_update_success=None, groups_count=None
    )
