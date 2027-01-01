"""Media Player platform for Evolution API."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.media_player import (
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import EvolutionApiError
from .coordinator import EvolutionApiConfigEntry
from .entity import EvolutionApiEntity
from .media import get_media_content

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EvolutionApiConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the media player of a config entry."""
    async_add_entities([EvolutionApiMediaPlayer(entry)])


class EvolutionApiMediaPlayer(EvolutionApiEntity, MediaPlayerEntity):
    """The instance as a media player that sends voice notes."""

    _attr_translation_key = "voice_speaker"
    _attr_icon = "mdi:whatsapp"
    _attr_device_class = MediaPlayerDeviceClass.SPEAKER
    _attr_supported_features = MediaPlayerEntityFeature.PLAY_MEDIA

    def __init__(self, entry: EvolutionApiConfigEntry) -> None:
        """Initialize the media player."""
        super().__init__(entry)
        self._client = entry.runtime_data.client
        self._attr_unique_id = f"{entry.entry_id}_mediaplayer"
        self._attr_state = MediaPlayerState.IDLE

    # Supported media types for audio sending
    SUPPORTED_MEDIA_TYPES = {"music", "audio", "voice", "sound"}

    async def async_play_media(
        self, media_type: str, media_id: str, **kwargs: Any
    ) -> None:
        """Play media (Send Audio to WhatsApp).

        Note: This media player only supports audio content. The media_type
        parameter is validated but the actual content is always sent as audio.

        Required in 'extra':
            - target: WhatsApp phone number or Group JID
        Optional in 'extra':
            - instance_id: Override the default Evolution API instance
        """
        # Validate media_type (warn but proceed for flexibility)
        if media_type and media_type.lower() not in self.SUPPORTED_MEDIA_TYPES:
            _LOGGER.warning(
                "Media type '%s' is not in supported types %s. "
                "This media player only sends audio to WhatsApp. Proceeding anyway.",
                media_type, self.SUPPORTED_MEDIA_TYPES
            )

        # 1. Extract Target & Instance from 'extra' data
        extra = kwargs.get("extra", {})
        target = extra.get("target")
        instance_override = extra.get("instance_id")

        if not target:
            _LOGGER.error(
                "Missing 'target'. Please provide 'extra: target: <phone_or_group>' in your service call. "
                "Example: extra: { target: '1234567890' }"
            )
            return

        _LOGGER.debug(
            "Sending audio to %s via instance %s (media_type: %s)",
            target, instance_override or self._instance_id, media_type
        )
        self._attr_state = MediaPlayerState.PLAYING
        self.async_write_ha_state()

        try:
            # 2. Resolve the media (handle local files, TTS URLs, media-source://)
            processed_audio = await get_media_content(self.hass, media_id)

            if not processed_audio:
                _LOGGER.error("Failed to process audio URL: %s", media_id)
                self._attr_state = MediaPlayerState.IDLE
                self.async_write_ha_state()
                return

            # 3. Send via API (passing target, audio, and optional instance override)
            await self._client.send_audio(
                number=target,
                audio_url=processed_audio,
                instance_id=instance_override
            )
        except ServiceValidationError:
            self._attr_state = MediaPlayerState.IDLE
            self.async_write_ha_state()
            raise
        except EvolutionApiError as err:
            _LOGGER.error("Failed to send audio via media player: %s", err)
            self._attr_state = MediaPlayerState.IDLE
            self.async_write_ha_state()
            return
        except Exception as err:
            _LOGGER.error("Unexpected error in media player: %s", err)
            self._attr_state = MediaPlayerState.IDLE
            self.async_write_ha_state()
            return

        # Return to idle immediately as it's a push operation
        self._attr_state = MediaPlayerState.IDLE
        self.async_write_ha_state()
