"""Turning a media address or path into what the Evolution API accepts."""
from __future__ import annotations

import base64
import logging
from pathlib import Path

from homeassistant.components import media_source
from homeassistant.components.media_player import async_process_play_media_url
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


def _encode_file(hass: HomeAssistant, file_path: str) -> str | None:
    """Read a local file as raw base64.

    Every user can call the actions, so only files in the folders that Home
    Assistant allows are read. Raises ServiceValidationError for other files.
    """
    path = Path(file_path)
    try:
        if not hass.config.is_allowed_path(file_path):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="path_not_allowed",
                translation_placeholders={"path": file_path},
            )
        if not path.exists():
            _LOGGER.error("File not found: %s", file_path)
            return None
        return base64.b64encode(path.read_bytes()).decode()
    except ServiceValidationError:
        raise
    except Exception as err:  # noqa: BLE001
        _LOGGER.error("Error reading file %s: %s", file_path, err)
        return None


def _describe(err: Exception) -> str:
    """Describe why a download failed.

    Addresses are left out, because they can give access to the file.
    """
    text = str(err)
    return text if text and "/" not in text else type(err).__name__


async def _download_media_source(hass: HomeAssistant, media_id: str) -> str | None:
    """Download a media source as raw base64."""
    try:
        play_media = await media_source.async_resolve_media(hass, media_id, None)
    except Exception as err:  # noqa: BLE001
        _LOGGER.error("Error resolving media-source: %s", err)
        return None

    try:
        url = play_media.url
        verify_ssl = True
        # Relative addresses are served by this Home Assistant itself. Most of
        # them need a login, which a signature takes the place of.
        if url.startswith("/"):
            path = async_process_play_media_url(hass, url, allow_relative_url=True)
            # The certificate is for the public name, not for this address.
            verify_ssl = not hass.http.ssl_certificate
            scheme = "http" if verify_ssl else "https"
            url = f"{scheme}://127.0.0.1:{hass.http.server_port}{path}"

        session = async_get_clientsession(hass, verify_ssl=verify_ssl)
        # A redirect could lead to another server, whose certificate has to be
        # checked, so it is not followed without verification.
        async with session.get(url, allow_redirects=verify_ssl) as response:
            if response.status != 200:
                _LOGGER.error("Failed to fetch media-source: %s", response.status)
                return None
            return base64.b64encode(await response.read()).decode()
    except Exception as err:  # noqa: BLE001
        _LOGGER.error("Error resolving media-source: %s", _describe(err))
        return None


async def get_media_content(hass: HomeAssistant, path_or_url: str) -> str | None:
    """Return a web address unchanged, or the content as raw base64.

    Web addresses are fetched by the Evolution API server. Media sources and
    local files are read here. Returns None when the media cannot be read, and
    raises ServiceValidationError when the file is in a folder that is not allowed.
    """
    if not path_or_url:
        return None
    if path_or_url.startswith("http"):
        return path_or_url
    if path_or_url.startswith("media-source://"):
        return await _download_media_source(hass, path_or_url)
    return await hass.async_add_executor_job(_encode_file, hass, path_or_url)
