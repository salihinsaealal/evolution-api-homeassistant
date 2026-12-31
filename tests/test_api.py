"""Tests for reactions and for the errors the server can answer with."""
from __future__ import annotations

import logging

import aiohttp
import pytest
from custom_components.evolution_api.api import (
    EvolutionApiAuthError,
    EvolutionApiConnectionError,
    EvolutionApiDisconnectedError,
    EvolutionApiError,
    EvolutionApiInstanceNotFoundError,
    EvolutionApiLicenseError,
    EvolutionApiNumberError,
)

DOMAIN = "evolution_api"
MESSAGES = "https://evo.test/message/"
TEXT = {"target": "60123", "message": "hi"}
UNREADABLE = "Evolution API sent a reply that could not be read."


async def _call(hass, action: str, data: dict) -> None:
    await hass.services.async_call(DOMAIN, action, data, blocking=True)


def _error_body(status: int, error: str, message) -> dict:
    return {"status": status, "error": error, "response": {"message": message}}


def _logged(caplog) -> str:
    """Return what the integration logged above debug level."""
    return "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("custom_components.evolution_api")
        and record.levelno > logging.DEBUG
    )


@pytest.mark.parametrize(
    ("data", "key"),
    [
        pytest.param(
            {"target": "123456789@g.us"},
            {"remoteJid": "123456789@g.us", "id": "ABC", "fromMe": True},
            id="group",
        ),
        pytest.param(
            {"target": "60123", "from_me": False},
            {"remoteJid": "60123@s.whatsapp.net", "id": "ABC", "fromMe": False},
            id="their-message",
        ),
    ],
)
async def test_reaction_key(hass, api, entry, setup_entry, data, key) -> None:
    """A reaction names the chat and whose message it answers."""
    await setup_entry(entry)

    await _call(hass, "send_reaction", {"message_id": "ABC", "reaction": "x", **data})

    assert api.requests == [
        (
            "POST",
            f"{MESSAGES}sendReaction/main",
            "key-1",
            {"key": key, "reaction": "x"},
        )
    ]


@pytest.mark.parametrize(
    ("target", "jid"),
    [
        pytest.param("60123456789", "60123456789@s.whatsapp.net", id="digits"),
        pytest.param("+60123456789", "60123456789@s.whatsapp.net", id="plus"),
        pytest.param(
            "+60 (12) 345-6789", "60123456789@s.whatsapp.net", id="punctuation"
        ),
        # The part after the colon is the device, not the number.
        pytest.param("60123456789:12", "60123456789@s.whatsapp.net", id="device"),
        pytest.param("120363000000000000", "120363000000000000@g.us", id="group"),
        pytest.param(
            "1203630000000-1600000000",
            "1203630000000-1600000000@g.us",
            id="hyphenated-group",
        ),
        pytest.param(
            "60123456789-1600000000",
            "60123456789-1600000000@g.us",
            id="short-hyphenated-group",
        ),
        pytest.param(
            "60123456789@s.whatsapp.net", "60123456789@s.whatsapp.net", id="person-jid"
        ),
        pytest.param(
            "60123456789-1600000000@g.us",
            "60123456789-1600000000@g.us",
            id="group-jid",
        ),
        pytest.param("100000000000000@lid", "100000000000000@lid", id="lid"),
    ],
)
async def test_reaction_address(hass, api, entry, setup_entry, target, jid) -> None:
    """A reaction accepts the same ways to write a target as a message."""
    await setup_entry(entry)

    await _call(
        hass, "send_reaction", {"target": target, "message_id": "ABC", "reaction": "x"}
    )

    ((_, _, _, body),) = api.requests
    assert body["key"]["remoteJid"] == jid


# The bodies are those of Evolution API 2.3.6, the licence one of 2.4.0.
@pytest.mark.parametrize(
    ("status", "body", "error", "text"),
    [
        pytest.param(
            401,
            _error_body(401, "Unauthorized", "Unauthorized"),
            EvolutionApiAuthError,
            "API key",
            id="bad-key",
        ),
        pytest.param(
            401,
            _error_body(
                401, "Internal Server Error", "Request failed with status code 401"
            ),
            EvolutionApiError,
            "could not fetch the file",
            id="file-host-refused",
        ),
        pytest.param(
            404,
            _error_body(404, "Not Found", ['The "main" instance does not exist']),
            EvolutionApiInstanceNotFoundError,
            "not found",
            id="no-instance",
        ),
        pytest.param(
            503,
            {"error": "service not activated", "code": "LICENSE_REQUIRED"},
            EvolutionApiLicenseError,
            "activated",
            id="licence",
        ),
        pytest.param(
            400,
            _error_body(400, "Bad Request", ["Error: Connection Closed"]),
            EvolutionApiDisconnectedError,
            "QR code",
            id="disconnected-while-sending",
        ),
        pytest.param(
            500,
            _error_body(500, "Internal Server Error", "Connection Closed"),
            EvolutionApiDisconnectedError,
            "QR code",
            id="disconnected-while-looking-up",
        ),
        pytest.param(
            400,
            _error_body(
                400,
                "Bad Request",
                [{"jid": "60123@s.whatsapp.net", "exists": False, "number": "60123"}],
            ),
            EvolutionApiNumberError,
            "not on WhatsApp",
            id="unknown-number",
        ),
        pytest.param(
            400,
            _error_body(400, "Bad Request", [{"exists": True}]),
            EvolutionApiError,
            "400",
            id="known-number",
        ),
        pytest.param(
            500,
            _error_body(500, "Internal Server Error", [{"exists": False}]),
            EvolutionApiError,
            "500",
            id="unknown-number-in-server-fault",
        ),
        pytest.param(
            503,
            _error_body(503, "Service Unavailable", "try later"),
            EvolutionApiError,
            "503.*try later",
            id="other",
        ),
    ],
)
async def test_server_error(
    hass, api, entry, setup_entry, status, body, error, text
) -> None:
    """Each failure raises its own error saying what to do."""
    await setup_entry(entry)
    api.respond("post", MESSAGES, status=status, json=body)

    with pytest.raises(EvolutionApiError, match=text) as raised:
        await _call(hass, "send_text", TEXT)

    assert type(raised.value) is error


async def test_unreadable_reply(hass, api, entry, setup_entry) -> None:
    """A reply that is not valid JSON is an API error, and is not retried."""
    await setup_entry(entry)
    api.respond("post", MESSAGES, text='{"key": ')

    with pytest.raises(EvolutionApiError) as raised:
        await _call(hass, "send_text", TEXT)

    assert type(raised.value) is EvolutionApiError
    assert str(raised.value) == UNREADABLE
    assert len(api.requests) == 1


async def test_missing_instance_is_not_named(hass, api, entry, setup_entry) -> None:
    """The message stays true when a call overrides the instance."""
    await setup_entry(entry)
    api.respond("post", MESSAGES, status=404, json={})

    with pytest.raises(EvolutionApiInstanceNotFoundError) as raised:
        await _call(hass, "send_text", {**TEXT, "instance_id": "other"})

    assert "main" not in str(raised.value)
    assert "other" not in str(raised.value)


@pytest.mark.parametrize(
    "number",
    [
        "60123456789",
        "+60123456789",
        "60123456789@s.whatsapp.net",
        "60123456789-1612345678@g.us",
        "120363012345678901@g.us",
        "60123456789:12@s.whatsapp.net",
        "60 12-345 6789",
        "+60 (12) 345-6789",
    ],
)
async def test_server_text_hides_recipients(
    hass, api, entry, setup_entry, caplog, number
) -> None:
    """Server text is passed on without phone numbers or JIDs."""
    await setup_entry(entry)
    api.respond("post", MESSAGES, status=400, text=f"Failed for {number}, code 1234")

    with pytest.raises(EvolutionApiError) as raised:
        await _call(hass, "send_text", TEXT)

    assert str(raised.value).endswith("400: Failed for [number], code 1234")
    assert "[number]" in _logged(caplog)
    assert "60123456789" not in _logged(caplog)
    assert "120363012345678901" not in _logged(caplog)


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(TimeoutError(), id="timeout"),
        pytest.param(
            aiohttp.ClientError("cannot connect to /x/60123456789"), id="refused"
        ),
    ],
)
@pytest.mark.parametrize(
    ("method", "url", "action", "data"),
    [
        pytest.param("post", MESSAGES, "send_text", TEXT, id="send"),
        pytest.param(
            "get", "https://evo.test/group/", "refresh_groups", {}, id="groups"
        ),
    ],
)
async def test_unreachable_server(
    hass, api, entry, setup_entry, caplog, failure, method, url, action, data
) -> None:
    """A server that does not answer is reported as unreachable."""
    await setup_entry(entry)
    api.respond(method, url, exc=failure)

    with pytest.raises(EvolutionApiConnectionError, match="Could not reach"):
        await _call(hass, action, data)

    assert "60123456789" not in _logged(caplog)


async def test_refresh_groups_logs_traceback_of_unexpected_error(
    hass, api, entry, setup_entry, caplog
) -> None:
    """A failure that is not an API error keeps its traceback in the log."""
    await setup_entry(entry)
    failure = RuntimeError("boom")
    api.respond("get", "https://evo.test/group/", exc=failure)

    with pytest.raises(RuntimeError):
        await _call(hass, "refresh_groups", {})

    records = [r for r in caplog.records if "refresh groups" in r.getMessage()]
    assert [r.exc_info[1] for r in records] == [failure]


@pytest.mark.parametrize(
    ("action", "data"),
    [
        pytest.param(
            "send_audio",
            {"target": "60123", "audio_url": "https://files.test/a.ogg"},
            id="audio",
        ),
        pytest.param(
            "send_sticker",
            {"target": "60123", "sticker_url": "https://files.test/a.webp"},
            id="sticker",
        ),
    ],
)
@pytest.mark.parametrize(
    ("status", "error", "text"),
    [
        (401, "Internal Server Error", "access to it was refused"),
        (403, "Internal Server Error", "access to it was refused"),
        (404, "Not Found", "the file was not found"),
        (500, "Internal Server Error", "its host returned error 500"),
    ],
)
async def test_file_host_failure(
    hass, api, entry, setup_entry, action, data, status, error, text
) -> None:
    """A failure of the file host is not blamed on the server or the instance."""
    await setup_entry(entry)
    body = _error_body(status, error, f"Request failed with status code {status}")
    api.respond("post", MESSAGES, status=status, json=body)

    with pytest.raises(EvolutionApiError, match="could not fetch the file") as raised:
        await _call(hass, action, data)

    assert type(raised.value) is EvolutionApiError
    assert text in str(raised.value)
