"""Turning a media address or path into what the Evolution API accepts."""
from __future__ import annotations

import base64
import logging
from pathlib import Path

from homeassistant.components import media_source
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

_LOGGER = logging.getLogger(__name__)


def _encode_file(file_path: str) -> str | None:
    """Read a local file as raw base64."""
    path = Path(file_path)
    try:
        if not path.exists():
            _LOGGER.error("File not found: %s", file_path)
            return None
        return base64.b64encode(path.read_bytes()).decode()
    except Exception as err:  # noqa: BLE001
        _LOGGER.error("Error reading file %s: %s", file_path, err)
        return None


async def _download_media_source(hass: HomeAssistant, media_id: str) -> str | None:
    """Download a media source as raw base64."""
    try:
        play_media = await media_source.async_resolve_media(hass, media_id, None)
        url = play_media.url
        # Relative addresses are served by this Home Assistant itself.
        if url.startswith("/"):
            url = f"http://127.0.0.1:{hass.http.server_port}{url}"

        async with async_get_clientsession(hass).get(url) as response:
            if response.status != 200:
                _LOGGER.error("Failed to fetch media-source: %s", response.status)
                return None
            return base64.b64encode(await response.read()).decode()
    except Exception as err:  # noqa: BLE001
        _LOGGER.error("Error resolving media-source: %s", err)
        return None


async def get_media_content(hass: HomeAssistant, path_or_url: str) -> str | None:
    """Return a web address unchanged, or the content as raw base64.

    Web addresses are fetched by the Evolution API server. Media sources and
    local files are read here. Returns None when the media cannot be read.
    """
    if not path_or_url:
        return None
    if path_or_url.startswith("http"):
        return path_or_url
    if path_or_url.startswith("media-source://"):
        return await _download_media_source(hass, path_or_url)
    return await hass.async_add_executor_job(_encode_file, path_or_url)
