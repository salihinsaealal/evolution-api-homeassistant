"""Who a message can be sent to."""
from __future__ import annotations

import re
from typing import NamedTuple

from homeassistant.config_entries import ConfigEntry

from .const import CONF_TARGET, SUBENTRY_RECIPIENT

GROUP_SUFFIX = "@g.us"


class Recipient(NamedTuple):
    """A saved recipient."""

    name: str
    target: str


def saved_recipients(entry: ConfigEntry) -> dict[str, Recipient]:
    """Return a copy of the saved recipients by subentry ID.

    Home Assistant edits subentries in place, so they cannot be compared later.
    """
    return {
        subentry.subentry_id: Recipient(subentry.title, subentry.data[CONF_TARGET])
        for subentry in entry.subentries.values()
        if subentry.subentry_type == SUBENTRY_RECIPIENT
    }


def normalize_person(value: str) -> str:
    """Return a phone number as digits only."""
    number = re.sub(r"[\s+()-]", "", value)
    if not re.fullmatch(r"[0-9]{7,15}", number):
        raise ValueError("Not a phone number")
    return number


def normalize_group(value: str) -> str:
    """Return a group ID as a full JID."""
    # Older group IDs are "<number>-<timestamp>", so hyphens stay.
    group_id = re.sub(r"[\s+()]", "", value).removesuffix(GROUP_SUFFIX)
    if not re.fullmatch(r"[0-9]+(-[0-9]+)?", group_id):
        raise ValueError("Not a group ID")
    return f"{group_id}{GROUP_SUFFIX}"
