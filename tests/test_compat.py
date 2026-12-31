"""Calls that work in 1.2.3 must keep sending the same request.

The expected values are literals on purpose. Do not build them from the
integration's own code.
"""
from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.components.media_source import PlayMedia
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

BASE = "https://evo.test"
PNG = "https://files.test/a.png"
THUMB = "\U0001F44D"

# (action, call data, url, body)
SEND_CASES = [
    pytest.param(
        "send_text",
        {"target": "60123", "message": "hi"},
        "https://evo.test/message/sendText/main",
        {"number": "60123", "text": "hi", "linkPreview": True},
        id="text-min",
    ),
    pytest.param(
        "send_text",
        {
            "target": "60123",
            "message": "hi",
            "delay": 1200,
            "link_preview": False,
            "mention_all": True,
            "instance_id": "other",
        },
        "https://evo.test/message/sendText/other",
        {
            "number": "60123",
            "text": "hi",
            "linkPreview": False,
            "delay": 1200,
            "mentionsEveryOne": True,
        },
        id="text-full",
    ),
    pytest.param(
        "send_text",
        {"target": "123456789@g.us", "message": "hi"},
        "https://evo.test/message/sendText/main",
        {"number": "123456789@g.us", "text": "hi", "linkPreview": True},
        id="text-group",
    ),
    pytest.param(
        "send_media",
        {"target": "60123", "media_url": PNG, "media_type": "image"},
        "https://evo.test/message/sendMedia/main",
        {
            "number": "60123",
            "mediatype": "image",
            "media": "https://files.test/a.png",
            "mimetype": "image/png",
        },
        id="media-min",
    ),
    pytest.param(
        "send_media",
        {
            "target": "60123",
            "media_url": "https://files.test/a.pdf",
            "media_type": "document",
            "caption": "Report",
            "filename": "a.pdf",
            "delay": 500,
            "instance_id": "other",
        },
        "https://evo.test/message/sendMedia/other",
        {
            "number": "60123",
            "mediatype": "document",
            "media": "https://files.test/a.pdf",
            "caption": "Report",
            "fileName": "a.pdf",
            "delay": 500,
            "mimetype": "application/pdf",
        },
        id="media-full",
    ),
    pytest.param(
        "send_media",
        {
            "target": "60123",
            "media_url": "https://files.test/a.mp4",
            "media_type": "video",
        },
        "https://evo.test/message/sendMedia/main",
        {
            "number": "60123",
            "mediatype": "video",
            "media": "https://files.test/a.mp4",
            "mimetype": "video/mp4",
        },
        id="media-video",
    ),
    pytest.param(
        "send_audio",
        {"target": "60123", "audio_url": "https://files.test/a.mp3"},
        "https://evo.test/message/sendWhatsAppAudio/main",
        {"number": "60123", "audio": "https://files.test/a.mp3"},
        id="audio-min",
    ),
    pytest.param(
        "send_audio",
        {
            "target": "60123",
            "audio_url": "https://files.test/a.mp3",
            "delay": 500,
            "instance_id": "other",
        },
        "https://evo.test/message/sendWhatsAppAudio/other",
        {"number": "60123", "audio": "https://files.test/a.mp3", "delay": 500},
        id="audio-full",
    ),
    pytest.param(
        "send_sticker",
        {"target": "60123", "sticker_url": "https://files.test/a.webp"},
        "https://evo.test/message/sendSticker/main",
        {"number": "60123", "sticker": "https://files.test/a.webp"},
        id="sticker-min",
    ),
    pytest.param(
        "send_sticker",
        {
            "target": "60123",
            "sticker_url": "https://files.test/a.webp",
            "delay": 500,
            "instance_id": "other",
        },
        "https://evo.test/message/sendSticker/other",
        {"number": "60123", "sticker": "https://files.test/a.webp", "delay": 500},
        id="sticker-full",
    ),
    pytest.param(
        "send_location",
        {"target": "60123", "latitude": 3.139, "longitude": 101.6869},
        "https://evo.test/message/sendLocation/main",
        {
            "number": "60123",
            "latitude": 3.139,
            "longitude": 101.6869,
            "name": "",
            "address": "",
        },
        id="location-min",
    ),
    pytest.param(
        "send_location",
        {
            "target": "60123",
            "latitude": 3.139,
            "longitude": 101.6869,
            "name": "Office",
            "address": "1 Main Street",
            "delay": 500,
            "instance_id": "other",
        },
        "https://evo.test/message/sendLocation/other",
        {
            "number": "60123",
            "latitude": 3.139,
            "longitude": 101.6869,
            "name": "Office",
            "address": "1 Main Street",
            "delay": 500,
        },
        id="location-full",
    ),
    pytest.param(
        "send_contact",
        {"target": "60123", "contact_name": "Ali", "contact_phone": "60999"},
        "https://evo.test/message/sendContact/main",
        {
            "number": "60123",
            "contact": [{"fullName": "Ali", "phoneNumber": "60999"}],
        },
        id="contact-min",
    ),
    pytest.param(
        "send_contact",
        {
            "target": "60123",
            "contact_name": "Ali",
            "contact_phone": "60999",
            "contact_email": "ali@example.com",
            "contact_organization": "Acme",
            "instance_id": "other",
        },
        "https://evo.test/message/sendContact/other",
        {
            "number": "60123",
            "contact": [
                {
                    "fullName": "Ali",
                    "phoneNumber": "60999",
                    "email": "ali@example.com",
                    "organization": "Acme",
                }
            ],
        },
        id="contact-full",
    ),
    pytest.param(
        "send_reaction",
        {"target": "60123", "message_id": "ABC", "reaction": THUMB},
        "https://evo.test/message/sendReaction/main",
        {
            "key": {"remoteJid": "60123@s.whatsapp.net", "id": "ABC", "fromMe": True},
            "reaction": THUMB,
        },
        id="reaction-min",
    ),
    pytest.param(
        "send_reaction",
        {
            "target": "60123",
            "message_id": "ABC",
            "reaction": THUMB,
            "instance_id": "other",
        },
        "https://evo.test/message/sendReaction/other",
        {
            "key": {"remoteJid": "60123@s.whatsapp.net", "id": "ABC", "fromMe": True},
            "reaction": THUMB,
        },
        id="reaction-full",
    ),
    pytest.param(
        "send_poll",
        {"target": "60123", "poll_name": "Lunch?", "poll_options": "Rice, Noodles"},
        "https://evo.test/message/sendPoll/main",
        {
            "number": "60123",
            "name": "Lunch?",
            "selectableCount": 1,
            "values": ["Rice", "Noodles"],
        },
        id="poll-min",
    ),
    pytest.param(
        "send_poll",
        {
            "target": "60123",
            "poll_name": "Lunch?",
            "poll_options": "Rice, Noodles, Soup",
            "max_selections": 2,
            "delay": 500,
            "instance_id": "other",
        },
        "https://evo.test/message/sendPoll/other",
        {
            "number": "60123",
            "name": "Lunch?",
            "selectableCount": 2,
            "values": ["Rice", "Noodles", "Soup"],
            "delay": 500,
        },
        id="poll-full",
    ),
    pytest.param(
        "send_text",
        {"target": "+60123456789", "message": "hi"},
        "https://evo.test/message/sendText/main",
        {"number": "+60123456789", "text": "hi", "linkPreview": True},
        id="text-plus",
    ),
    pytest.param(
        "send_text",
        {"target": "60 12-345 6789", "message": "hi"},
        "https://evo.test/message/sendText/main",
        {"number": "60 12-345 6789", "text": "hi", "linkPreview": True},
        id="text-spaces",
    ),
    pytest.param(
        "send_text",
        {"target": "60123@s.whatsapp.net", "message": "hi"},
        "https://evo.test/message/sendText/main",
        {"number": "60123@s.whatsapp.net", "text": "hi", "linkPreview": True},
        id="text-jid",
    ),
    pytest.param(
        "send_text",
        {"target": "120363012345678901", "message": "hi"},
        "https://evo.test/message/sendText/main",
        {"number": "120363012345678901", "text": "hi", "linkPreview": True},
        id="text-bare-group-id",
    ),
    pytest.param(
        "send_contact",
        {"target": "60123", "contact_name": "Ali", "contact_phone": "+60123456789"},
        "https://evo.test/message/sendContact/main",
        {
            "number": "60123",
            "contact": [{"fullName": "Ali", "phoneNumber": "+60123456789"}],
        },
        id="contact-plus",
    ),
    pytest.param(
        "check_number",
        {"phone_number": "+60123456789"},
        "https://evo.test/chat/whatsappNumbers/main",
        {"numbers": ["+60123456789"]},
        id="check-number-plus",
    ),
    # check_number and refresh_groups have no optional fields.
    pytest.param(
        "check_number",
        {"phone_number": "60123"},
        "https://evo.test/chat/whatsappNumbers/main",
        {"numbers": ["60123"]},
        id="check-number",
    ),
]


async def _call(hass, domain: str, action: str, data: dict) -> None:
    await hass.services.async_call(domain, action, data, blocking=True)
    await hass.async_block_till_done()


@pytest.mark.parametrize(("action", "data", "url", "body"), SEND_CASES)
async def test_action_request(
    hass, api, entry, setup_entry, action, data, url, body
) -> None:
    """Each action makes exactly one request, unchanged since 1.2.3."""
    await setup_entry(entry)

    await _call(hass, "evolution_api", action, data)

    assert api.requests == [("POST", url, "key-1", body)]


async def test_refresh_groups_request(hass, api, entry, setup_entry) -> None:
    """Refreshing groups fetches the list without participants."""
    await setup_entry(entry)

    await _call(hass, "evolution_api", "refresh_groups", {})

    assert api.requests == [
        (
            "GET",
            f"{BASE}/group/fetchAllGroups/main?getParticipants=false",
            "key-1",
            None,
        )
    ]


async def test_unique_ids(hass, entry, setup_entry) -> None:
    """Existing entities keep their unique IDs."""
    await setup_entry(entry)

    registry = er.async_get(hass)
    unique_ids = {
        (item.domain, item.unique_id)
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
    }

    assert unique_ids >= {
        ("sensor", f"{entry.entry_id}_connection_status"),
        ("sensor", f"{entry.entry_id}_groups_count"),
        ("button", f"{entry.entry_id}_refresh_groups"),
        ("button", f"{entry.entry_id}_refresh_connection"),
        ("media_player", f"{entry.entry_id}_mediaplayer"),
    }


@pytest.mark.parametrize(
    ("action", "field", "extra", "endpoint", "body"),
    [
        pytest.param(
            "send_media",
            "media_url",
            {"media_type": "image"},
            "sendMedia",
            {
                "number": "60123",
                "mediatype": "image",
                "media": "aGVsbG8=",
                "mimetype": "image/png",
            },
            id="media",
        ),
        pytest.param(
            "send_audio",
            "audio_url",
            {},
            "sendWhatsAppAudio",
            {"number": "60123", "audio": "aGVsbG8="},
            id="audio",
        ),
        pytest.param(
            "send_sticker",
            "sticker_url",
            {},
            "sendSticker",
            {"number": "60123", "sticker": "aGVsbG8="},
            id="sticker",
        ),
    ],
)
async def test_file_path_is_sent_as_base64(
    hass, api, entry, setup_entry, tmp_path, action, field, extra, endpoint, body
) -> None:
    """A local file is sent as raw base64, without a data URI prefix."""
    await setup_entry(entry)
    path = tmp_path / "file.bin"
    path.write_bytes(b"hello")

    await _call(
        hass,
        "evolution_api",
        action,
        {"target": "60123", field: str(path), **extra},
    )

    assert api.requests == [
        ("POST", f"{BASE}/message/{endpoint}/main", "key-1", body)
    ]


@pytest.mark.parametrize(
    ("resolved", "download"),
    [
        pytest.param(
            "https://files.test/a.mp3", "https://files.test/a.mp3", id="absolute"
        ),
        pytest.param(
            "/media/local/a.mp3?authSig=x",
            "http://127.0.0.1:8765/media/local/a.mp3?authSig=x",
            id="relative",
        ),
    ],
)
async def test_media_source_is_sent_as_base64(
    hass, api, aioclient_mock, entry, setup_entry, resolved, download
) -> None:
    """A media source is downloaded and sent as raw base64.

    A relative address is fetched from this Home Assistant's own port.
    """
    assert await async_setup_component(hass, "http", {"http": {}})
    hass.http.server_port = 8765
    await setup_entry(entry)
    aioclient_mock.get(download, content=b"hello")
    before = len(aioclient_mock.mock_calls)

    with patch(
        "homeassistant.components.media_source.async_resolve_media",
        return_value=PlayMedia(resolved, "audio/mpeg"),
    ) as resolve:
        await _call(
            hass,
            "evolution_api",
            "send_audio",
            {
                "target": "60123",
                "audio_url": "media-source://media_source/local/a.mp3",
            },
        )

    assert resolve.call_args.args[1] == "media-source://media_source/local/a.mp3"
    assert [
        (method.upper(), str(url), body)
        for method, url, body, _ in aioclient_mock.mock_calls[before:]
    ] == [
        ("GET", download, None),
        (
            "POST",
            f"{BASE}/message/sendWhatsAppAudio/main",
            {"number": "60123", "audio": "aGVsbG8="},
        ),
    ]


@pytest.mark.parametrize(
    ("extra", "instance"),
    [
        pytest.param({"target": "60123"}, "main", id="default-instance"),
        pytest.param(
            {"target": "60123", "instance_id": "other"}, "other", id="override"
        ),
    ],
)
async def test_voice_speaker_sends_to_extra_target(
    hass, api, entry, setup_entry, extra, instance
) -> None:
    """Playing media on the voice speaker sends audio to extra.target."""
    await setup_entry(entry)
    entity_id = er.async_get(hass).async_get_entity_id(
        "media_player", "evolution_api", f"{entry.entry_id}_mediaplayer"
    )

    await _call(
        hass,
        "media_player",
        "play_media",
        {
            "entity_id": entity_id,
            "media_content_id": "https://files.test/a.mp3",
            "media_content_type": "music",
            "extra": extra,
        },
    )

    assert api.requests == [
        (
            "POST",
            f"{BASE}/message/sendWhatsAppAudio/{instance}",
            "key-1",
            {"number": "60123", "audio": "https://files.test/a.mp3"},
        )
    ]
