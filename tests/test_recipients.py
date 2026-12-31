"""Tests for normalising what a message is sent to."""
from __future__ import annotations

import pytest
from custom_components.evolution_api.recipients import (
    normalize_group,
    normalize_person,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("+60 12-345 6789", "60123456789"),
        ("(60) 12 3456789", "60123456789"),
        ("60\u00a0123456789\n", "60123456789"),
        ("1234567", "1234567"),
        ("123456789012345", "123456789012345"),
    ],
)
def test_normalize_person(value, expected) -> None:
    """A number is reduced to its digits."""
    assert normalize_person(value) == expected


@pytest.mark.parametrize(
    "value",
    ["", "123456", "1234567890123456", "60abc456789", "\u0661" * 10, "1@g.us"],
)
def test_normalize_person_rejects(value) -> None:
    """Anything but 7 to 15 digits is refused."""
    with pytest.raises(ValueError):
        normalize_person(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("120363000000000000", "120363000000000000@g.us"),
        (" 120363000000000000@g.us ", "120363000000000000@g.us"),
        ("60123456789-1600000000", "60123456789-1600000000@g.us"),
        ("+60123456789-1600000000@g.us", "60123456789-1600000000@g.us"),
    ],
)
def test_normalize_group(value, expected) -> None:
    """A group ID keeps its hyphen and ends in @g.us."""
    assert normalize_group(value) == expected


@pytest.mark.parametrize(
    "value",
    ["", "@g.us", "x@s.whatsapp.net", "60123456789@s.whatsapp.net", "Family", "1-", "1-2-3"],
)
def test_normalize_group_rejects(value) -> None:
    """Names, people and incomplete IDs are refused."""
    with pytest.raises(ValueError):
        normalize_group(value)
