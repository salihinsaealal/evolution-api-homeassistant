"""Tests for saved recipients and returned data in the actions."""
from __future__ import annotations

import json
from pathlib import Path
from types import MappingProxyType
from unittest.mock import patch

import custom_components.evolution_api as integration
import pytest
import voluptuous as vol
from homeassistant.components.media_source import PlayMedia
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util.yaml import load_yaml_dict

DOMAIN = "evolution_api"
FOLDER = Path(integration.__file__).parent
SERVER_TWO = "https://evo2.test/message"
ALICE = "notify.whatsapp_alice"
ALICE_NUMBER = "60111111111"
FAMILY_JID = "120363000000000001@g.us"

# action: (data besides the receiver, endpoint, body besides the receiver)
SENDS = {
    "send_text": (
        {"message": "hi"},
        "sendText",
        {"text": "hi", "linkPreview": True},
    ),
    "send_media": (
        {"media_url": "https://files.test/a.png", "media_type": "image"},
        "sendMedia",
        {
            "mediatype": "image",
            "media": "https://files.test/a.png",
            "mimetype": "image/png",
        },
    ),
    "send_audio": (
        {"audio_url": "https://files.test/a.mp3"},
        "sendWhatsAppAudio",
        {"audio": "https://files.test/a.mp3"},
    ),
    "send_sticker": (
        {"sticker_url": "https://files.test/a.webp"},
        "sendSticker",
        {"sticker": "https://files.test/a.webp"},
    ),
    "send_location": (
        {"latitude": 3.1, "longitude": 101.6},
        "sendLocation",
        {"latitude": 3.1, "longitude": 101.6, "name": "", "address": ""},
    ),
    "send_contact": (
        {"contact_name": "Ali", "contact_phone": "60456"},
        "sendContact",
        {"contact": [{"fullName": "Ali", "phoneNumber": "60456"}]},
    ),
    "send_reaction": (
        {"message_id": "ABC", "reaction": "x"},
        "sendReaction",
        {"reaction": "x"},
    ),
    "send_poll": (
        {"poll_name": "Lunch?", "poll_options": "A, B"},
        "sendPoll",
        {"name": "Lunch?", "selectableCount": 1, "values": ["A", "B"]},
    ),
}
each_send_action = pytest.mark.parametrize("action", SENDS)


def _add(hass, entry, name: str, target: str) -> ConfigSubentry:
    kind = "group" if "@" in target else "person"
    subentry = ConfigSubentry(
        data=MappingProxyType({"target": target, "kind": kind}),
        subentry_type="recipient",
        title=name,
        unique_id=target,
    )
    hass.config_entries.async_add_subentry(entry, subentry)
    return subentry


async def _call(hass, action: str, receiver: dict, **kwargs):
    return await hass.services.async_call(
        DOMAIN, action, {**SENDS[action][0], **receiver}, blocking=True, **kwargs
    )


def _text(err: ServiceValidationError) -> str:
    """Return the text; some Home Assistant versions drop the last full stop."""
    return f"{str(err).removesuffix('.')}."


def _request(action: str, target: str) -> tuple:
    """Return the request that sends to target through the second server."""
    _, endpoint, body = SENDS[action]
    if action == "send_reaction":
        jid = target if "@" in target else f"{target}@s.whatsapp.net"
        receiver = {"key": {"remoteJid": jid, "id": "ABC", "fromMe": True}}
    else:
        receiver = {"number": target}
    return ("POST", f"{SERVER_TWO}/{endpoint}/second", "key-2", {**receiver, **body})


@pytest.fixture
async def alice(hass, entry, entry_two, setup_entry) -> ConfigSubentry:
    """Return a recipient saved on the second of two loaded servers."""
    await setup_entry(entry)
    await setup_entry(entry_two)
    subentry = _add(hass, entry_two, "Alice", ALICE_NUMBER)
    await hass.async_block_till_done()
    return subentry


@each_send_action
async def test_recipient_uses_its_own_server(hass, api, alice, action) -> None:
    """A recipient is messaged through the server it was saved on."""
    assert await _call(hass, action, {"recipient": ALICE}) is None

    assert api.requests == [_request(action, ALICE_NUMBER)]


@each_send_action
async def test_group_recipient(hass, api, entry_two, alice, action) -> None:
    """A saved group is addressed by its JID."""
    _add(hass, entry_two, "Family", FAMILY_JID)
    await hass.async_block_till_done()

    await _call(hass, action, {"recipient": "notify.whatsapp_family"})

    assert api.requests == [_request(action, FAMILY_JID)]


@each_send_action
async def test_renamed_entity(hass, api, alice, action) -> None:
    """A recipient is found by whatever entity ID it has now."""
    er.async_get(hass).async_update_entity(ALICE, new_entity_id="notify.sister")
    await hass.async_block_till_done()

    await _call(hass, action, {"recipient": "notify.sister"})

    assert api.requests == [_request(action, ALICE_NUMBER)]
    with pytest.raises(ServiceValidationError):
        await _call(hass, action, {"recipient": ALICE})


async def test_disabled_entity(hass, api, alice) -> None:
    """A recipient whose entity is disabled can still be messaged."""
    er.async_get(hass).async_update_entity(
        ALICE, disabled_by=er.RegistryEntryDisabler.USER
    )
    await hass.async_block_till_done()
    assert hass.states.get(ALICE) is None

    await _call(hass, "send_text", {"recipient": ALICE})

    assert api.requests == [_request("send_text", ALICE_NUMBER)]


async def test_edited_recipient(hass, api, entry_two, alice) -> None:
    """A changed target is used at once."""
    hass.config_entries.async_update_subentry(
        entry_two, alice, data={"target": FAMILY_JID, "kind": "group"}
    )

    await _call(hass, "send_text", {"recipient": ALICE})

    assert api.requests == [_request("send_text", FAMILY_JID)]


async def test_recipient_during_first_poll(hass, api, starting_entry) -> None:
    """A recipient can be messaged before the server answers the first poll."""
    subentry = _add(hass, starting_entry, "Alice", ALICE_NUMBER)
    # Registered here because waiting for the platform would wait for the poll.
    item = er.async_get(hass).async_get_or_create(
        "notify",
        DOMAIN,
        f"{starting_entry.entry_id}_{subentry.subentry_id}_notify",
        config_entry=starting_entry,
        config_subentry_id=subentry.subentry_id,
    )

    await _call(hass, "send_text", {"recipient": item.entity_id})

    assert [(url, body["number"]) for _, url, _, body in api.requests] == [
        ("https://evo.test/message/sendText/main", ALICE_NUMBER)
    ]


@each_send_action
@pytest.mark.parametrize(
    ("receiver", "message"),
    [
        pytest.param({}, "Enter a target, or choose a saved recipient.", id="neither"),
        pytest.param(
            {"target": "60123", "recipient": ALICE},
            "Use either a target or a saved recipient, not both.",
            id="both",
        ),
        pytest.param(
            {"recipient": ALICE, "instance_id": "other"},
            "Remove the instance ID. "
            "A saved recipient always uses the instance it was added to.",
            id="recipient-and-instance",
        ),
    ],
)
async def test_invalid_combination(
    hass, api, alice, action, receiver, message
) -> None:
    """A call has to say who gets the message in exactly one way."""
    with pytest.raises(vol.Invalid) as raised:
        await _call(hass, action, receiver)

    assert str(raised.value) == message
    assert api.requests == []


async def test_only_one_recipient(hass, api, alice) -> None:
    """A list of recipients is refused."""
    with pytest.raises(vol.Invalid):
        await _call(hass, "send_text", {"recipient": [ALICE]})

    assert api.requests == []


@each_send_action
@pytest.mark.parametrize("case", ["unknown", "other-integration", "other-domain"])
async def test_not_a_recipient(hass, api, alice, action, case) -> None:
    """Only the notify entities of this integration are recipients."""
    registry = er.async_get(hass)
    # Users may name a recipient after its number.
    entity_id = f"notify.whatsapp_{ALICE_NUMBER}"
    if case == "other-integration":
        registry.async_get_or_create(
            "notify", "demo", "1", suggested_object_id=f"whatsapp_{ALICE_NUMBER}"
        )
    elif case == "other-domain":
        entity_id = "sensor.evolution_api_second_groups"
    assert (registry.async_get(entity_id) is None) is (case == "unknown")

    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, action, {"recipient": entity_id})

    assert _text(raised.value) == (
        "This is not a saved recipient. "
        "Choose a notify entity that belongs to Evolution API."
    )
    assert api.requests == []


async def test_deleted_recipient(hass, api, entry_two, alice) -> None:
    """A recipient cannot be messaged from the moment it is deleted."""
    hass.config_entries.async_remove_subentry(entry_two, alice.subentry_id)

    with pytest.raises(ServiceValidationError, match="not a saved recipient"):
        await _call(hass, "send_text", {"recipient": ALICE})

    assert api.requests == []


@each_send_action
async def test_recipient_of_unloaded_server(
    hass, api, entry_two, alice, action
) -> None:
    """Another server that is loaded does not step in."""
    assert await hass.config_entries.async_unload(entry_two.entry_id)

    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, action, {"recipient": ALICE})

    assert _text(raised.value) == (
        "The Evolution API server of this recipient is not loaded. "
        "Check the integration in Settings > Devices & services."
    )
    assert api.requests == []


@each_send_action
@pytest.mark.parametrize(
    "receiver",
    [
        pytest.param({"target": "60123"}, id="target"),
        pytest.param({"recipient": ALICE}, id="recipient"),
    ],
)
async def test_send_response(hass, api, alice, action, receiver) -> None:
    """A send action returns the IDs of the message it sent."""
    reply = {
        "key": {"id": "ABC", "remoteJid": "60123@s.whatsapp.net", "fromMe": True},
        "status": "PENDING",
    }
    for server in ("https://evo.test", "https://evo2.test"):
        api.respond("post", f"{server}/message/", json=reply)

    assert await _call(hass, action, receiver, return_response=True) == {
        "message_id": "ABC",
        "chat_id": "60123@s.whatsapp.net",
    }
    assert await _call(hass, action, receiver) is None


@pytest.mark.parametrize(
    "reply",
    ["{}", "null", "[]", '"sent"', '{"key": null}', '{"key": "ABC"}', '{"key": {}}'],
)
async def test_send_response_without_ids(hass, api, alice, reply) -> None:
    """The message was sent, so a reply without IDs is not an error."""
    api.respond("post", "https://evo.test/message/", text=reply)

    assert await _call(
        hass, "send_text", {"target": "60123"}, return_response=True
    ) == {"message_id": None, "chat_id": None}


@pytest.mark.parametrize(
    ("reply", "results"),
    [
        pytest.param(
            [{"jid": "60123@s.whatsapp.net", "exists": True, "number": "60123"}],
            [{"jid": "60123@s.whatsapp.net", "exists": True, "number": "60123"}],
            id="list",
        ),
        pytest.param([], [], id="empty"),
        pytest.param({"message": "no"}, [], id="not-a-list"),
    ],
)
async def test_check_number_response(hass, api, alice, reply, results) -> None:
    """Checking a number returns the server's list."""
    api.respond("post", "https://evo.test/chat/", json=reply)
    call = (DOMAIN, "check_number", {"phone_number": "60123"})

    assert await hass.services.async_call(
        *call, blocking=True, return_response=True
    ) == {"results": results}
    assert await hass.services.async_call(*call, blocking=True) is None


def test_action_forms() -> None:
    """The recipient picker follows the target and lists only recipients."""
    actions = load_yaml_dict(str(FOLDER / "services.yaml"))

    for action in SENDS:
        fields = actions[action]["fields"]
        assert list(fields)[:2] == ["target", "recipient"]
        assert fields["target"]["required"] is False
        assert fields["recipient"]["required"] is False
        assert fields["recipient"]["selector"] == {
            "entity": {"filter": [{"integration": DOMAIN, "domain": "notify"}]}
        }


async def test_which_actions_return_data(hass, alice) -> None:
    """Every action but refresh_groups can return data."""
    returning = {
        action
        for action in hass.services.async_services()[DOMAIN]
        if hass.services.supports_response(DOMAIN, action)
        is SupportsResponse.OPTIONAL
    }

    assert returning == {*SENDS, "check_number"}


def test_texts_are_identical() -> None:
    """Both text files say the same."""
    texts = json.loads((FOLDER / "strings.json").read_text())

    assert json.loads((FOLDER / "translations/en.json").read_text()) == texts
    for action in SENDS:
        assert "recipient" in texts["services"][action]["fields"]


@pytest.mark.parametrize("change", ["delete", "edit"])
@pytest.mark.parametrize(
    ("action", "field"),
    [
        ("send_media", "media_url"),
        ("send_audio", "audio_url"),
        ("send_sticker", "sticker_url"),
    ],
)
async def test_recipient_changed_while_media_is_read(
    hass, api, aioclient_mock, entry_two, alice, action, field, change
) -> None:
    """The recipient counts as it is when the media is ready to be sent."""
    url = "https://files.test/a.bin"
    aioclient_mock.get(url, content=b"hello")

    async def _change_recipient(*args) -> PlayMedia:
        if change == "delete":
            hass.config_entries.async_remove_subentry(entry_two, alice.subentry_id)
        else:
            hass.config_entries.async_update_subentry(
                entry_two, alice, data={"target": FAMILY_JID, "kind": "group"}
            )
        return PlayMedia(url, "audio/mpeg")

    call = _call(hass, action, {"recipient": ALICE, field: "media-source://x/a.bin"})
    with patch(
        "homeassistant.components.media_source.async_resolve_media", _change_recipient
    ):
        if change == "delete":
            with pytest.raises(ServiceValidationError, match="not a saved recipient"):
                await call
        else:
            await call

    sent = [body for method, _, body, _ in aioclient_mock.mock_calls if method == "POST"]
    assert [body["number"] for body in sent] == (
        [] if change == "delete" else [FAMILY_JID]
    )
