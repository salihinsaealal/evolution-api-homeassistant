"""Tests that the examples in the README are calls the actions accept."""
from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import voluptuous as vol
import yaml
from homeassistant.helpers.template import Template

DOMAIN = "evolution_api"
README = Path(__file__).parent.parent / "README.md"

# Shows calls that no longer work.
OUTDATED = "Before (v1.1.x)"

# What the templates in the examples refer to.
STATES = {"person.john": {"latitude": 3.139, "longitude": 101.6869}}
VARIABLES = {"sent": {"message_id": "BAE5F5A632EAE722", "chat_id": None}}


def _yaml_blocks(text: str) -> Iterator[tuple[str, str]]:
    """Return the heading above each YAML example, and the example."""
    heading = ""
    for match in re.finditer(
        r"^```(\w*)\n(.*?)^```$|^#+ ([^\n]+)$", text, re.MULTILINE | re.DOTALL
    ):
        if match[3]:
            heading = match[3].strip()
        elif match[1] == "yaml":
            yield heading, match[2]


def _calls(node: Any) -> Iterator[tuple[str, dict[str, Any]]]:
    """Return the name and data of each of our actions, however deep it is."""
    if isinstance(node, list):
        for item in node:
            yield from _calls(item)
    elif isinstance(node, dict):
        name = node.get("action", node.get("service"))
        if isinstance(name, str) and name.startswith(f"{DOMAIN}."):
            yield name.removeprefix(f"{DOMAIN}."), node.get("data") or {}
        for item in node.values():
            yield from _calls(item)


def _examples(text: str) -> list[tuple[str, dict[str, Any]]]:
    """Return the calls in every example that should work."""
    return [
        call
        for heading, block in _yaml_blocks(text)
        if heading != OUTDATED
        for call in _calls(yaml.safe_load(block))
    ]


@pytest.fixture
async def check(hass, entry, setup_entry):
    """Return a helper that checks a call the way Home Assistant does."""
    await setup_entry(entry)
    for entity_id, attributes in STATES.items():
        hass.states.async_set(entity_id, "not_home", attributes)

    def _check(name: str, data: dict[str, Any]) -> None:
        services = hass.services.async_services()[DOMAIN]
        assert name in services, f"There is no action {DOMAIN}.{name}"
        rendered = {
            key: Template(value, hass).async_render(VARIABLES, parse_result=False)
            if isinstance(value, str)
            else value
            for key, value in data.items()
        }
        if schema := services[name].schema:
            schema(rendered)

    return _check


async def test_readme_examples(hass, check) -> None:
    """Every action with fields has an example, and all examples are valid."""
    examples = _examples(README.read_text(encoding="utf-8"))

    for name, data in examples:
        check(name, data)

    with_fields = {
        name
        for name, service in hass.services.async_services()[DOMAIN].items()
        if service.schema
    }
    assert with_fields <= {name for name, _ in examples}


BROKEN = """
## Example

```yaml
sequence:
  - if: []
    then:
      - action: evolution_api.send_text
        data:
          phone_number: "15551234567"
          message: Hello
```
"""


async def test_broken_example_is_noticed(check) -> None:
    """A call the action would refuse fails, wherever it is in the example."""
    ((name, data),) = _examples(BROKEN)

    with pytest.raises(vol.Invalid):
        check(name, data)


def test_outdated_examples_are_skipped() -> None:
    """The calls for 1.1.x are there to show what has to change."""
    assert _examples(BROKEN.replace("## Example", f"#### {OUTDATED}")) == []
