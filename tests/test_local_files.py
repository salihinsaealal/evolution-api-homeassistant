"""Tests for which files on the Home Assistant machine can be sent."""
from __future__ import annotations

import pytest
from homeassistant.exceptions import ServiceValidationError

DOMAIN = "evolution_api"
ACTIONS = [
    pytest.param(
        "send_media", {"target": "60123", "media_type": "image"}, "media_url", id="media"
    ),
    pytest.param("send_audio", {"target": "60123"}, "audio_url", id="audio"),
    pytest.param("send_sticker", {"target": "60123"}, "sticker_url", id="sticker"),
]


@pytest.fixture
def www(hass, tmp_path):
    """Return the only folder that files can be sent from."""
    hass.config.config_dir = str(tmp_path)
    folder = tmp_path / "www"
    folder.mkdir()
    hass.config.allowlist_external_dirs = {str(folder.resolve())}
    (tmp_path / "secrets.yaml").write_text("password: hunter2")
    return folder


async def _send(hass, action, data, field, path) -> None:
    await hass.services.async_call(
        DOMAIN, action, {**data, field: str(path)}, blocking=True
    )


@pytest.mark.parametrize(("action", "data", "field"), ACTIONS)
@pytest.mark.parametrize(
    "path", ["secrets.yaml", "www/../secrets.yaml", "www/link.jpg", "missing.jpg"]
)
async def test_other_folders_are_refused(
    hass, api, entry, setup_entry, www, action, data, field, path
) -> None:
    """A file outside the allowed folders is not sent, however it is written.

    A missing file gets the same answer, which does not tell whether it exists.
    """
    await setup_entry(entry)
    (www / "link.jpg").symlink_to(www.parent / "secrets.yaml")
    full_path = f"{www.parent}/{path}"

    with pytest.raises(ServiceValidationError) as err:
        await _send(hass, action, data, field, full_path)

    assert err.value.translation_key == "path_not_allowed"
    assert err.value.translation_placeholders == {"path": full_path}
    assert "allowlist_external_dirs" in str(err.value)
    assert api.requests == []


@pytest.mark.parametrize(("action", "data", "field"), ACTIONS)
async def test_allowed_folder_is_sent(
    hass, api, entry, setup_entry, www, action, data, field
) -> None:
    """A file in an allowed folder is sent."""
    await setup_entry(entry)
    (www / "file.bin").write_bytes(b"hello")

    await _send(hass, action, data, field, www / "file.bin")

    assert len(api.requests) == 1
    assert "aGVsbG8=" in api.requests[0][3].values()


async def test_media_player_refuses_other_folders(
    hass, api, entry, setup_entry, www
) -> None:
    """The media player refuses the file too, and is ready for the next one."""
    await setup_entry(entry)
    (player,) = hass.states.async_entity_ids("media_player")

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            "media_player",
            "play_media",
            {
                "entity_id": player,
                "media_content_id": str(www.parent / "secrets.yaml"),
                "media_content_type": "music",
                "extra": {"target": "60123"},
            },
            blocking=True,
        )

    assert err.value.translation_key == "path_not_allowed"
    assert hass.states.get(player).state == "idle"
    assert api.requests == []
