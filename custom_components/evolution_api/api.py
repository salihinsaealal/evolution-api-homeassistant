"""Evolution API client for Home Assistant."""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from typing import Any

import aiohttp

from .const import (
    API_ENDPOINT_CONNECTION_STATE,
    API_ENDPOINT_FETCH_ALL_GROUPS,
    API_ENDPOINT_SEND_TEXT,
    API_ENDPOINT_SEND_MEDIA,
    API_ENDPOINT_SEND_AUDIO,
    API_ENDPOINT_SEND_STICKER,
    API_ENDPOINT_SEND_LOCATION,
    API_ENDPOINT_SEND_CONTACT,
    API_ENDPOINT_SEND_REACTION,
    API_ENDPOINT_SEND_POLL,
    API_ENDPOINT_CHECK_IS_WHATSAPP,
    API_ENDPOINT_FIND_CONTACTS,
    DEFAULT_TIMEOUT,
    GROUPS_TIMEOUT,
)

_LOGGER = logging.getLogger(__name__)

# The server passes on the failure when the host of a file sent by URL does not
# hand it over. This is the text of its HTTP library, axios.
_FILE_HOST_FAILED = re.compile(r"Request failed with status code (\d{3})")

# A phone number, which can be written with spaces and brackets, group ID or JID.
_RECIPIENT = re.compile(r"\+?\(?\d+(?:[ ()-]{1,3}\d+)*(?::\d+)?(?:@[\w-]+(?:\.[\w-]+)*)?")


def _redact(text: str) -> str:
    """Remove recipients from text that ends up in errors and logs."""

    def _replace(match: re.Match[str]) -> str:
        digits = sum(char.isdigit() for char in match[0])
        return "[number]" if digits >= 7 else match[0]

    return _RECIPIENT.sub(_replace, text)


def _complete_jid(number: str) -> str:
    """Return the full address of a target.

    The server does this itself for messages, but not for the chat named in a
    reaction. These follow its rules, without those for certain countries.
    """
    if "@" in number:
        return number
    number = re.sub(r":[0-9]+", "", number)
    number = re.sub(r"[\s+()]", "", number)
    # Older group IDs are "<number>-<timestamp>". The server misses those of
    # fewer than 24 characters, which are still too long for a phone number.
    if ("-" in number and len(number) >= 24) or (
        re.fullmatch(r"[0-9]+-[0-9]{10}", number) and len(number) >= 19
    ):
        return f"{re.sub(r'[^0-9-]', '', number)}@g.us"
    number = re.sub(r"[^0-9]", "", number)
    return f"{number}@g.us" if len(number) >= 18 else f"{number}@s.whatsapp.net"


class EvolutionApiError(Exception):
    """Base exception for Evolution API errors."""


class EvolutionApiConnectionError(EvolutionApiError):
    """Exception for connection errors."""

    @classmethod
    def from_error(cls, err: Exception) -> EvolutionApiConnectionError:
        """Describe why the server could not be reached."""
        reason = _redact(str(err))
        if not reason and isinstance(err, TimeoutError):
            reason = "timed out"
        message = (
            "Could not reach the Evolution API server. "
            "Check the server URL and that the server is running."
        )
        return cls(f"{message} ({reason})" if reason else message)


class EvolutionApiAuthError(EvolutionApiError):
    """Exception for authentication errors."""


class EvolutionApiDisconnectedError(EvolutionApiError):
    """The instance is not connected to WhatsApp."""


class EvolutionApiInstanceNotFoundError(EvolutionApiError):
    """The server does not know the instance."""


class EvolutionApiNumberError(EvolutionApiError):
    """The recipient is not on WhatsApp."""


class EvolutionApiLicenseError(EvolutionApiError):
    """The server has not been activated."""


def _response_error(status: int, text: str) -> EvolutionApiError:
    """Return the error for a response the server marked as failed."""
    if match := _FILE_HOST_FAILED.search(text):
        return _file_error(match[1])
    if status == 401:
        return EvolutionApiAuthError(
            "The server rejected the API key. "
            "Check it in the integration settings."
        )
    if status == 503 and "LICENSE_REQUIRED" in text:
        return EvolutionApiLicenseError(
            "The Evolution API server is not activated. "
            "Open its manager page and activate it."
        )
    if status == 404:
        return EvolutionApiInstanceNotFoundError(
            "Instance not found. Check the instance name and the server URL."
        )
    if "Connection Closed" in text:
        return EvolutionApiDisconnectedError(
            "WhatsApp is disconnected. "
            "Open the Evolution API manager and scan the QR code."
        )
    if status == 400 and re.search(r'"exists"\s*:\s*false', text):
        return EvolutionApiNumberError(
            "That number is not on WhatsApp. Check that it has the country code."
        )
    return EvolutionApiError(f"The server returned error {status}: {_redact(text)}")


def _file_error(status: str) -> EvolutionApiError:
    """Return the error for a file the server could not fetch."""
    if status in ("401", "403"):
        reason = (
            "because access to it was refused. "
            "Use a link that opens without signing in."
        )
    elif status == "404":
        reason = "because the file was not found. Check the link."
    else:
        reason = f"because its host returned error {status}."
    return EvolutionApiError(f"The server could not fetch the file, {reason}")


class EvolutionApiClient:
    """Evolution API client."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        server_url: str,
        instance_id: str,
        api_key: str,
        verify_ssl: bool = True,
    ) -> None:
        """Initialize the API client."""
        self._session = session
        self._server_url = server_url.rstrip("/")
        self._instance_id = instance_id
        self._api_key = api_key
        self._verify_ssl = verify_ssl
        # Called when a request through the instance itself is answered with a
        # 401, unless it was for the connection state, whose caller sees that.
        # For another instance the key may just not be valid.
        self.on_unauthorized: Callable[[], None] | None = None

    @property
    def headers(self) -> dict[str, str]:
        """Return the headers for API requests."""
        return {
            "apikey": self._api_key,
            "Content-Type": "application/json",
        }

    async def _request(
        self,
        method: str,
        endpoint: str,
        data: dict[str, Any] | None = None,
        include_instance: bool = True,
        instance_id: str | None = None,
    ) -> dict[str, Any]:
        """Make a request to the Evolution API."""
        target_instance = instance_id if instance_id else self._instance_id
        report_401 = (
            target_instance == self._instance_id
            and endpoint != API_ENDPOINT_CONNECTION_STATE
        )

        if include_instance:
            url = f"{self._server_url}{endpoint}/{target_instance}"
        else:
            url = f"{self._server_url}{endpoint}"

        # The server waits out the delay, in milliseconds, before it answers.
        delay = data.get("delay", 0) if data else 0
        timeout = DEFAULT_TIMEOUT + delay / 1000

        try:
            async with asyncio.timeout(timeout):
                if method.upper() == "GET":
                    async with self._session.get(
                        url, headers=self.headers, ssl=self._verify_ssl
                    ) as response:
                        return await self._handle_response(response, report_401)
                elif method.upper() == "POST":
                    async with self._session.post(
                        url,
                        headers=self.headers,
                        json=data,
                        ssl=self._verify_ssl,
                        # Replaces the session's own limit of five minutes,
                        # which a long delay can exceed.
                        timeout=aiohttp.ClientTimeout(
                            total=None, sock_connect=DEFAULT_TIMEOUT
                        ),
                    ) as response:
                        return await self._handle_response(response, report_401)
                elif method.upper() == "PUT":
                    async with self._session.put(
                        url, headers=self.headers, json=data, ssl=self._verify_ssl
                    ) as response:
                        return await self._handle_response(response, report_401)
                elif method.upper() == "DELETE":
                    async with self._session.delete(
                        url, headers=self.headers, ssl=self._verify_ssl
                    ) as response:
                        return await self._handle_response(response, report_401)
                else:
                    raise ValueError(f"Unsupported HTTP method: {method}")
        except (asyncio.TimeoutError, aiohttp.ClientError) as err:
            error = EvolutionApiConnectionError.from_error(err)
            _LOGGER.error("%s", error)
            raise error from err

    async def _handle_response(
        self, response: aiohttp.ClientResponse, report_401: bool = True
    ) -> dict[str, Any]:
        """Handle the API response."""
        if response.status >= 400:
            error = _response_error(response.status, await response.text())
            if response.status == 401 and report_401 and self.on_unauthorized:
                self.on_unauthorized()
            raise error

        try:
            return await response.json()
        except aiohttp.ContentTypeError:
            return {"status": response.status, "message": await response.text()}
        except ValueError as err:
            # The server accepted the request, so a message may already have
            # gone out. Trying again could send it twice.
            raise EvolutionApiError(
                "Evolution API sent a reply that could not be read."
            ) from err

    # ==================== Instance Methods ====================

    async def get_connection_state(self) -> dict[str, Any]:
        """Return what the server says about the instance.

        The "state" in it can be missing, for example when a proxy answered
        with a page of its own.
        """
        result = await self._request("GET", API_ENDPOINT_CONNECTION_STATE)
        instance = result.get("instance", {}) if isinstance(result, dict) else None
        if not isinstance(instance, dict):
            raise EvolutionApiError("The server did not return a connection state.")
        return instance

    async def check_connection(self) -> bool:
        """Check if the instance is connected.

        API errors are raised so callers can tell them apart from a
        reachable server whose instance is not connected to WhatsApp.
        """
        state = (await self.get_connection_state()).get("state")
        if not isinstance(state, str):
            raise EvolutionApiError("The server did not return a connection state.")
        return state.upper() == "OPEN"

    # ==================== Message Methods ====================

    async def send_text(
        self,
        number: str,
        text: str,
        delay: int | None = None,
        link_preview: bool = True,
        mention_all: bool = False,
        mentioned: list[str] | None = None,
        instance_id: str | None = None,
    ) -> dict[str, Any]:
        """Send a text message."""
        payload: dict[str, Any] = {
            "number": number,
            "text": text,
            "linkPreview": link_preview,
        }
        if delay:
            payload["delay"] = delay
        if mention_all:
            payload["mentionsEveryOne"] = True
        if mentioned:
            payload["mentioned"] = mentioned

        _LOGGER.debug("Sending text message to %s", number)
        return await self._request("POST", API_ENDPOINT_SEND_TEXT, payload, instance_id=instance_id)

    async def send_media(
        self,
        number: str,
        media_url: str,
        media_type: str,
        caption: str | None = None,
        filename: str | None = None,
        delay: int | None = None,
        instance_id: str | None = None,
    ) -> dict[str, Any]:
        """Send a media message (image, video, document)."""
        payload: dict[str, Any] = {
            "number": number,
            "mediatype": media_type,
            "media": media_url,
        }
        if caption:
            payload["caption"] = caption
        if filename:
            payload["fileName"] = filename
        if delay:
            payload["delay"] = delay

        # Set mimetype based on media type
        mimetype_map = {
            "image": "image/png",
            "video": "video/mp4",
            "document": "application/pdf",
        }
        payload["mimetype"] = mimetype_map.get(media_type, "application/octet-stream")

        _LOGGER.debug("Sending %s to %s", media_type, number)
        return await self._request("POST", API_ENDPOINT_SEND_MEDIA, payload, instance_id=instance_id)

    async def send_audio(
        self,
        number: str,
        audio_url: str,
        delay: int | None = None,
        instance_id: str | None = None,
    ) -> dict[str, Any]:
        """Send an audio message (voice note)."""
        payload: dict[str, Any] = {
            "number": number,
            "audio": audio_url,
        }
        if delay:
            payload["delay"] = delay

        _LOGGER.debug("Sending audio to %s", number)
        return await self._request("POST", API_ENDPOINT_SEND_AUDIO, payload, instance_id=instance_id)

    async def send_sticker(
        self,
        number: str,
        sticker_url: str,
        delay: int | None = None,
        instance_id: str | None = None,
    ) -> dict[str, Any]:
        """Send a sticker message."""
        payload: dict[str, Any] = {
            "number": number,
            "sticker": sticker_url,
        }
        if delay:
            payload["delay"] = delay

        _LOGGER.debug("Sending sticker to %s", number)
        return await self._request("POST", API_ENDPOINT_SEND_STICKER, payload, instance_id=instance_id)

    async def send_location(
        self,
        number: str,
        latitude: float,
        longitude: float,
        name: str | None = None,
        address: str | None = None,
        delay: int | None = None,
        instance_id: str | None = None,
    ) -> dict[str, Any]:
        """Send a location message."""
        payload: dict[str, Any] = {
            "number": number,
            "latitude": latitude,
            "longitude": longitude,
            # The server rejects a location without these two.
            "name": name or "",
            "address": address or "",
        }
        if delay:
            payload["delay"] = delay

        _LOGGER.debug("Sending location to %s", number)
        return await self._request("POST", API_ENDPOINT_SEND_LOCATION, payload, instance_id=instance_id)

    async def send_contact(
        self,
        number: str,
        contact_name: str,
        contact_phone: str,
        contact_email: str | None = None,
        contact_organization: str | None = None,
        instance_id: str | None = None,
    ) -> dict[str, Any]:
        """Send a contact message."""
        contact: dict[str, Any] = {
            "fullName": contact_name,
            "phoneNumber": contact_phone,
        }
        if contact_email:
            contact["email"] = contact_email
        if contact_organization:
            contact["organization"] = contact_organization

        payload = {
            "number": number,
            "contact": [contact],
        }

        _LOGGER.debug("Sending contact to %s", number)
        return await self._request("POST", API_ENDPOINT_SEND_CONTACT, payload, instance_id=instance_id)

    async def send_reaction(
        self,
        number: str,
        message_id: str,
        reaction: str,
        instance_id: str | None = None,
        from_me: bool = True,
    ) -> dict[str, Any]:
        """Send a reaction to a message."""
        payload = {
            "key": {
                "remoteJid": _complete_jid(number),
                "id": message_id,
                "fromMe": from_me,
            },
            "reaction": reaction,
        }

        _LOGGER.debug("Sending reaction to message %s", message_id)
        return await self._request("POST", API_ENDPOINT_SEND_REACTION, payload, instance_id=instance_id)

    async def send_poll(
        self,
        number: str,
        poll_name: str,
        options: list[str],
        max_selections: int = 1,
        delay: int | None = None,
        instance_id: str | None = None,
    ) -> dict[str, Any]:
        """Send a poll message."""
        payload: dict[str, Any] = {
            "number": number,
            "name": poll_name,
            "selectableCount": max_selections,
            "values": options,
        }
        if delay:
            payload["delay"] = delay

        _LOGGER.debug("Sending poll to %s", number)
        return await self._request("POST", API_ENDPOINT_SEND_POLL, payload, instance_id=instance_id)

    # ==================== Chat Methods ====================

    async def check_is_whatsapp(self, numbers: list[str]) -> dict[str, Any]:
        """Check if phone numbers are registered on WhatsApp."""
        payload = {"numbers": numbers}
        _LOGGER.debug("Checking WhatsApp numbers: %s", numbers)
        return await self._request("POST", API_ENDPOINT_CHECK_IS_WHATSAPP, payload)

    async def find_contacts(self) -> list[dict[str, Any]]:
        """Return every contact the server knows."""
        result = await self._request("POST", API_ENDPOINT_FIND_CONTACTS, {})
        if not isinstance(result, list):
            raise EvolutionApiError("The server did not return a list of contacts")
        return result

    # ==================== Group Methods ====================

    async def fetch_all_groups(self, get_participants: bool = False) -> list[dict[str, Any]]:
        """Fetch all groups the instance is part of."""
        # API requires getParticipants query parameter to be present
        url = f"{self._server_url}{API_ENDPOINT_FETCH_ALL_GROUPS}/{self._instance_id}?getParticipants={'true' if get_participants else 'false'}"

        try:
            async with asyncio.timeout(GROUPS_TIMEOUT):
                async with self._session.get(
                    url, headers=self.headers, ssl=self._verify_ssl
                ) as response:
                    result = await self._handle_response(response)
                    if not isinstance(result, list):
                        raise EvolutionApiError(
                            "The server did not return a list of groups"
                        )
                    return [group for group in result if isinstance(group, dict)]
        except (asyncio.TimeoutError, aiohttp.ClientError) as err:
            error = EvolutionApiConnectionError.from_error(err)
            _LOGGER.error("Error fetching groups: %s", error)
            raise error from err

    # ==================== Profile Methods ====================

    async def get_instance_info(self) -> dict[str, Any]:
        """Get comprehensive instance information."""
        try:
            instance_data = await self.get_connection_state()

            return {
                "state": instance_data.get("state", "unknown"),
                "owner": instance_data.get("owner", ""),
                "profile_name": instance_data.get("profileName", ""),
                "profile_picture_url": instance_data.get("profilePictureUrl", ""),
                "phone_number": instance_data.get("owner", "").replace("@s.whatsapp.net", ""),
            }
        except EvolutionApiError as err:
            _LOGGER.error("Error getting instance info: %s", err)
            return {
                "state": "error",
                "error": str(err),
            }
