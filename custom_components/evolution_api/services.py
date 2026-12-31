"""Actions of the Evolution API integration."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import voluptuous as vol

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .api import EvolutionApiClient, EvolutionApiError
from .const import (
    ATTR_AUDIO_URL,
    ATTR_CONTACT_EMAIL,
    ATTR_CONTACT_NAME,
    ATTR_CONTACT_ORG,
    ATTR_CONTACT_PHONE,
    ATTR_DELAY,
    ATTR_FILENAME,
    ATTR_FROM_ME,
    ATTR_INSTANCE_ID,
    ATTR_LATITUDE,
    ATTR_LINK_PREVIEW,
    ATTR_LOCATION_ADDRESS,
    ATTR_LOCATION_NAME,
    ATTR_LONGITUDE,
    ATTR_MEDIA_CAPTION,
    ATTR_MEDIA_TYPE,
    ATTR_MEDIA_URL,
    ATTR_MENTION_ALL,
    ATTR_MESSAGE,
    ATTR_MESSAGE_ID,
    ATTR_PHONE_NUMBER,
    ATTR_POLL_MAX_SELECTIONS,
    ATTR_POLL_NAME,
    ATTR_POLL_OPTIONS,
    ATTR_REACTION,
    ATTR_RECIPIENT,
    ATTR_STICKER_URL,
    ATTR_TARGET,
    DOMAIN,
    SERVICE_CHECK_NUMBER,
    SERVICE_REFRESH_GROUPS,
    SERVICE_SEND_AUDIO,
    SERVICE_SEND_CONTACT,
    SERVICE_SEND_LOCATION,
    SERVICE_SEND_MEDIA,
    SERVICE_SEND_POLL,
    SERVICE_SEND_REACTION,
    SERVICE_SEND_STICKER,
    SERVICE_SEND_TEXT,
)
from .coordinator import EvolutionApiConfigEntry, is_ready
from .groups import async_refresh_groups
from .media import get_media_content
from .recipients import resolve_recipient

_LOGGER = logging.getLogger(__name__)


def _validate_receiver(data: dict[str, Any]) -> dict[str, Any]:
    """Check that exactly one receiver is given."""
    if ATTR_TARGET not in data and ATTR_RECIPIENT not in data:
        raise vol.Invalid("Enter a target, or choose a saved recipient.")
    if ATTR_TARGET in data and ATTR_RECIPIENT in data:
        raise vol.Invalid("Use either a target or a saved recipient, not both.")
    if ATTR_RECIPIENT in data and ATTR_INSTANCE_ID in data:
        raise vol.Invalid(
            "Remove the instance ID. "
            "A saved recipient always uses the instance it was added to."
        )
    return data


def _send_schema(fields: dict[vol.Marker, Any]) -> vol.All:
    """Return the schema of a send action: who gets the message, and fields."""
    return vol.All(
        vol.Schema(
            {
                vol.Optional(ATTR_TARGET): cv.string,
                vol.Optional(ATTR_RECIPIENT): cv.entity_id,
                vol.Optional(ATTR_INSTANCE_ID): cv.string,
                **fields,
            }
        ),
        _validate_receiver,
    )


SERVICE_SEND_TEXT_SCHEMA = _send_schema(
    {
        vol.Required(ATTR_MESSAGE): cv.string,
        vol.Optional(ATTR_DELAY, default=0): cv.positive_int,
        vol.Optional(ATTR_LINK_PREVIEW, default=True): cv.boolean,
        vol.Optional(ATTR_MENTION_ALL, default=False): cv.boolean,
    }
)

SERVICE_SEND_MEDIA_SCHEMA = _send_schema(
    {
        vol.Required(ATTR_MEDIA_URL): cv.string,
        vol.Required(ATTR_MEDIA_TYPE): vol.In(["image", "video", "document"]),
        vol.Optional(ATTR_MEDIA_CAPTION): cv.string,
        vol.Optional(ATTR_FILENAME): cv.string,
        vol.Optional(ATTR_DELAY, default=0): cv.positive_int,
    }
)

SERVICE_SEND_AUDIO_SCHEMA = _send_schema(
    {
        vol.Required(ATTR_AUDIO_URL): cv.string,
        vol.Optional(ATTR_DELAY, default=0): cv.positive_int,
    }
)

SERVICE_SEND_STICKER_SCHEMA = _send_schema(
    {
        vol.Required(ATTR_STICKER_URL): cv.string,
        vol.Optional(ATTR_DELAY, default=0): cv.positive_int,
    }
)

SERVICE_SEND_LOCATION_SCHEMA = _send_schema(
    {
        vol.Required(ATTR_LATITUDE): vol.Coerce(float),
        vol.Required(ATTR_LONGITUDE): vol.Coerce(float),
        vol.Optional(ATTR_LOCATION_NAME): cv.string,
        vol.Optional(ATTR_LOCATION_ADDRESS): cv.string,
        vol.Optional(ATTR_DELAY, default=0): cv.positive_int,
    }
)

SERVICE_SEND_CONTACT_SCHEMA = _send_schema(
    {
        vol.Required(ATTR_CONTACT_NAME): cv.string,
        vol.Required(ATTR_CONTACT_PHONE): cv.string,
        vol.Optional(ATTR_CONTACT_EMAIL): cv.string,
        vol.Optional(ATTR_CONTACT_ORG): cv.string,
    }
)

SERVICE_SEND_REACTION_SCHEMA = _send_schema(
    {
        vol.Required(ATTR_MESSAGE_ID): cv.string,
        vol.Required(ATTR_REACTION): cv.string,
        vol.Optional(ATTR_FROM_ME, default=True): cv.boolean,
    }
)

SERVICE_SEND_POLL_SCHEMA = _send_schema(
    {
        vol.Required(ATTR_POLL_NAME): cv.string,
        vol.Required(ATTR_POLL_OPTIONS): cv.string,
        vol.Optional(ATTR_POLL_MAX_SELECTIONS, default=1): cv.positive_int,
        vol.Optional(ATTR_DELAY, default=0): cv.positive_int,
    }
)

SERVICE_CHECK_NUMBER_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_PHONE_NUMBER): cv.string,
    }
)


def _ready_entries(hass: HomeAssistant) -> list[EvolutionApiConfigEntry]:
    """Return the entries that can send, in the order they were added."""
    return [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if is_ready(entry)
    ]


def _no_ready_entry() -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN, translation_key="no_loaded_entry"
    )


@callback
def get_default_entry(hass: HomeAssistant) -> EvolutionApiConfigEntry:
    """Return the first entry that can send, which actions send through."""
    if entries := _ready_entries(hass):
        return entries[0]
    raise _no_ready_entry()


@callback
def _get_receiver(call: ServiceCall) -> tuple[EvolutionApiClient, str]:
    """Return who gets the message, and the client to send it with."""
    if entity_id := call.data.get(ATTR_RECIPIENT):
        entry, target = resolve_recipient(call.hass, entity_id)
    else:
        entry, target = get_default_entry(call.hass), call.data[ATTR_TARGET]
    return entry.runtime_data.client, target


def _message_ids(reply: Any) -> ServiceResponse:
    """Return the IDs of a sent message, as far as the server gave them."""
    key = reply.get("key") if isinstance(reply, dict) else None
    if not isinstance(key, dict):
        key = {}
    return {"message_id": key.get("id"), "chat_id": key.get("remoteJid")}


@contextmanager
def _log_failure(action: str) -> Iterator[None]:
    """Log why an action failed before passing the error on."""
    try:
        yield
    except (EvolutionApiError, ValueError) as err:
        _LOGGER.error("Failed to %s: %s", action, err)
        raise


async def _resolve_media(hass: HomeAssistant, kind: str, media: str) -> str:
    """Return the media in a form the server accepts, or raise ValueError."""
    if content := await get_media_content(hass, media):
        return content
    raise ValueError(f"Could not resolve {kind}: {media}")


async def _async_prepare_media(
    call: ServiceCall, kind: str, media: str
) -> tuple[EvolutionApiClient, str, str]:
    """Return the client, who gets the message, and the media to send."""
    client, number = _get_receiver(call)
    content = await _resolve_media(call.hass, kind, media)
    if ATTR_RECIPIENT in call.data:
        # It may have been deleted or edited while the media was read.
        client, number = _get_receiver(call)
    return client, number, content


async def _async_send_text(call: ServiceCall) -> ServiceResponse:
    """Send a text message."""
    client, number = _get_receiver(call)
    with _log_failure("send text message"):
        reply = await client.send_text(
            number=number,
            text=call.data[ATTR_MESSAGE],
            delay=call.data[ATTR_DELAY],
            link_preview=call.data[ATTR_LINK_PREVIEW],
            mention_all=call.data[ATTR_MENTION_ALL],
            instance_id=call.data.get(ATTR_INSTANCE_ID),
        )
    return _message_ids(reply)


async def _async_send_media(call: ServiceCall) -> ServiceResponse:
    """Send an image, video or document."""
    with _log_failure("send media"):
        client, number, content = await _async_prepare_media(
            call, "media", call.data[ATTR_MEDIA_URL]
        )
        reply = await client.send_media(
            number=number,
            media_url=content,
            media_type=call.data[ATTR_MEDIA_TYPE],
            caption=call.data.get(ATTR_MEDIA_CAPTION),
            filename=call.data.get(ATTR_FILENAME),
            delay=call.data[ATTR_DELAY],
            instance_id=call.data.get(ATTR_INSTANCE_ID),
        )
    return _message_ids(reply)


async def _async_send_audio(call: ServiceCall) -> ServiceResponse:
    """Send a voice note."""
    with _log_failure("send audio"):
        client, number, content = await _async_prepare_media(
            call, "audio", call.data[ATTR_AUDIO_URL]
        )
        reply = await client.send_audio(
            number=number,
            audio_url=content,
            delay=call.data[ATTR_DELAY],
            instance_id=call.data.get(ATTR_INSTANCE_ID),
        )
    return _message_ids(reply)


async def _async_send_sticker(call: ServiceCall) -> ServiceResponse:
    """Send a sticker."""
    with _log_failure("send sticker"):
        client, number, content = await _async_prepare_media(
            call, "sticker", call.data[ATTR_STICKER_URL]
        )
        reply = await client.send_sticker(
            number=number,
            sticker_url=content,
            delay=call.data[ATTR_DELAY],
            instance_id=call.data.get(ATTR_INSTANCE_ID),
        )
    return _message_ids(reply)


async def _async_send_location(call: ServiceCall) -> ServiceResponse:
    """Send a location."""
    client, number = _get_receiver(call)
    with _log_failure("send location"):
        reply = await client.send_location(
            number=number,
            latitude=call.data[ATTR_LATITUDE],
            longitude=call.data[ATTR_LONGITUDE],
            name=call.data.get(ATTR_LOCATION_NAME),
            address=call.data.get(ATTR_LOCATION_ADDRESS),
            delay=call.data[ATTR_DELAY],
            instance_id=call.data.get(ATTR_INSTANCE_ID),
        )
    return _message_ids(reply)


async def _async_send_contact(call: ServiceCall) -> ServiceResponse:
    """Send a contact card."""
    client, number = _get_receiver(call)
    with _log_failure("send contact"):
        reply = await client.send_contact(
            number=number,
            contact_name=call.data[ATTR_CONTACT_NAME],
            contact_phone=call.data[ATTR_CONTACT_PHONE],
            contact_email=call.data.get(ATTR_CONTACT_EMAIL),
            contact_organization=call.data.get(ATTR_CONTACT_ORG),
            instance_id=call.data.get(ATTR_INSTANCE_ID),
        )
    return _message_ids(reply)


async def _async_send_reaction(call: ServiceCall) -> ServiceResponse:
    """React to a message."""
    client, number = _get_receiver(call)
    with _log_failure("send reaction"):
        reply = await client.send_reaction(
            number=number,
            message_id=call.data[ATTR_MESSAGE_ID],
            reaction=call.data[ATTR_REACTION],
            from_me=call.data[ATTR_FROM_ME],
            instance_id=call.data.get(ATTR_INSTANCE_ID),
        )
    return _message_ids(reply)


async def _async_send_poll(call: ServiceCall) -> ServiceResponse:
    """Send a poll. The options arrive as one comma-separated string."""
    client, number = _get_receiver(call)
    options = [option.strip() for option in call.data[ATTR_POLL_OPTIONS].split(",")]
    with _log_failure("send poll"):
        reply = await client.send_poll(
            number=number,
            poll_name=call.data[ATTR_POLL_NAME],
            options=[option for option in options if option],
            max_selections=call.data[ATTR_POLL_MAX_SELECTIONS],
            delay=call.data[ATTR_DELAY],
            instance_id=call.data.get(ATTR_INSTANCE_ID),
        )
    return _message_ids(reply)


async def _async_check_number(call: ServiceCall) -> ServiceResponse:
    """Check whether a number is on WhatsApp."""
    client = get_default_entry(call.hass).runtime_data.client
    with _log_failure("check number"):
        results = await client.check_is_whatsapp([call.data[ATTR_PHONE_NUMBER]])
    return {"results": results if isinstance(results, list) else []}


async def _async_refresh_groups(call: ServiceCall) -> None:
    """Refresh the groups of every server.

    A failing server is logged. The action fails only when all of them do.
    """
    entries = _ready_entries(call.hass)
    if not entries:
        raise _no_ready_entry()

    results = await asyncio.gather(
        *(async_refresh_groups(call.hass, entry) for entry in entries),
        return_exceptions=True,
    )

    errors = []
    for entry, result in zip(entries, results, strict=True):
        if isinstance(result, BaseException):
            # Anything but an API error is a bug, so keep its traceback.
            _LOGGER.error(
                "Failed to refresh groups for %s: %s",
                entry.title,
                result,
                exc_info=None if isinstance(result, EvolutionApiError) else result,
            )
            errors.append(result)
    if len(errors) == len(entries):
        raise errors[0]


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions."""
    for service, handler, schema in (
        (SERVICE_SEND_TEXT, _async_send_text, SERVICE_SEND_TEXT_SCHEMA),
        (SERVICE_SEND_MEDIA, _async_send_media, SERVICE_SEND_MEDIA_SCHEMA),
        (SERVICE_SEND_AUDIO, _async_send_audio, SERVICE_SEND_AUDIO_SCHEMA),
        (SERVICE_SEND_STICKER, _async_send_sticker, SERVICE_SEND_STICKER_SCHEMA),
        (SERVICE_SEND_LOCATION, _async_send_location, SERVICE_SEND_LOCATION_SCHEMA),
        (SERVICE_SEND_CONTACT, _async_send_contact, SERVICE_SEND_CONTACT_SCHEMA),
        (SERVICE_SEND_REACTION, _async_send_reaction, SERVICE_SEND_REACTION_SCHEMA),
        (SERVICE_SEND_POLL, _async_send_poll, SERVICE_SEND_POLL_SCHEMA),
        (SERVICE_CHECK_NUMBER, _async_check_number, SERVICE_CHECK_NUMBER_SCHEMA),
    ):
        hass.services.async_register(
            DOMAIN,
            service,
            handler,
            schema=schema,
            supports_response=SupportsResponse.OPTIONAL,
        )
    hass.services.async_register(
        DOMAIN, SERVICE_REFRESH_GROUPS, _async_refresh_groups
    )
