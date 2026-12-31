"""Tests for the config flow and its texts."""
from __future__ import annotations

import json
from pathlib import Path

import aiohttp
import pytest

COMPONENT = Path(__file__).parent.parent / "custom_components" / "evolution_api"


def _read(path: str) -> dict:
    return json.loads((COMPONENT / path).read_text(encoding="utf-8"))


def test_text_files_are_equal() -> None:
    """strings.json and the English translation stay identical."""
    assert _read("strings.json") == _read("translations/en.json")


async def test_user_form_supplies_example_url(hass) -> None:
    """The example address reaches the form as a placeholder."""
    result = await hass.config_entries.flow.async_init(
        "evolution_api", context={"source": "user"}
    )

    assert result["type"] == "form"
    assert result["step_id"] == "user"
    assert result["description_placeholders"] == {
        "docs_url": "https://doc.evolution-api.com/v2/api-reference",
        "example_url": "https://your-server.com",
    }
    text = _read("translations/en.json")["config"]["step"]["user"]
    assert "{example_url}" in text["data_description"]["server_url"]


USER_INPUT = {
    "server_url": "https://evo.test",
    "instance_id": "main",
    "api_key": "key-1",
    "verify_ssl": True,
}

# (answer of the server, error shown on the form)
FAILURES = [
    pytest.param({"status": 401}, "invalid_auth", id="bad-key"),
    pytest.param(
        {"exc": aiohttp.ClientError()}, "cannot_connect", id="unreachable"
    ),
    pytest.param({"status": 404}, "instance_not_found", id="no-instance"),
    pytest.param(
        {"json": {"instance": {"state": "close"}}},
        "instance_not_connected",
        id="closed",
    ),
    pytest.param(
        {"status": 503, "text": '{"code": "LICENSE_REQUIRED"}'},
        "license_required",
        id="no-license",
    ),
    pytest.param({"json": {}}, "cannot_connect", id="no-state"),
    pytest.param({"json": []}, "cannot_connect", id="list"),
    pytest.param({"json": {"instance": None}}, "cannot_connect", id="null-instance"),
]


@pytest.mark.parametrize(("answer", "error"), FAILURES)
async def test_setup_form_error(hass, api, answer, error) -> None:
    """The setup form says why the server cannot be used."""
    api.respond("get", "https://evo.test/instance/", **answer)

    result = await hass.config_entries.flow.async_init(
        "evolution_api", context={"source": "user"}, data=USER_INPUT
    )

    assert result["errors"] == {"base": error}
    assert error in _read("translations/en.json")["config"]["error"]


@pytest.mark.parametrize(("answer", "error"), FAILURES)
async def test_options_form_error(
    hass, api, entry, setup_entry, answer, error
) -> None:
    """The Configure screen says why the settings cannot be used."""
    await setup_entry(entry)
    form = await hass.config_entries.options.async_init(entry.entry_id)
    api.respond("get", "https://evo.test/instance/", **answer)

    result = await hass.config_entries.options.async_configure(
        form["flow_id"], USER_INPUT
    )

    assert result["errors"] == {"base": error}
    assert error in _read("translations/en.json")["options"]["error"]


async def test_options_form_unexpected_answer(hass, api, entry, setup_entry) -> None:
    """The Configure screen has no text of its own for an unexpected answer."""
    await setup_entry(entry)
    form = await hass.config_entries.options.async_init(entry.entry_id)
    api.respond("get", "https://evo.test/instance/", exc=RuntimeError())

    result = await hass.config_entries.options.async_configure(
        form["flow_id"], USER_INPUT
    )

    assert result["errors"] == {"base": "cannot_connect"}


async def test_options_form_saves(hass, api, entry, setup_entry) -> None:
    """The Configure screen shows the current settings and saves changed ones."""
    await setup_entry(entry)
    form = await hass.config_entries.options.async_init(entry.entry_id)
    assert {str(key): key.default() for key in form["data_schema"].schema} == dict(
        entry.data
    )

    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {**USER_INPUT, "api_key": "key-new"}
    )
    await hass.async_block_till_done()

    assert result["type"] == "create_entry"
    assert entry.data["api_key"] == "key-new"
    assert entry.unique_id == "https://evo.test_main"
