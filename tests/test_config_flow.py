"""Tests for the config flow and its texts."""
from __future__ import annotations

import json
from pathlib import Path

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
