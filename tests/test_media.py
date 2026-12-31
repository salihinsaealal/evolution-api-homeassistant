"""Tests for reading media sources through Home Assistant's own web server."""
from __future__ import annotations

import asyncio
import base64
import datetime
import ipaddress
import ssl
from unittest.mock import patch

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer, unused_port
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from homeassistant.components.http import HomeAssistantView
from homeassistant.components.media_source import PlayMedia
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

DOMAIN = "evolution_api"
SOUND = b"not really a sound"
LOCAL = "media-source://media_source/local"


@pytest.fixture
async def serve(socket_enabled):
    """Return a helper that starts a web server on this machine."""
    servers = []

    async def _serve(app: web.Application, port: int | None = None, tls=None) -> str:
        server = TestServer(app, host="127.0.0.1", port=port)
        servers.append(server)
        await server.start_server(ssl=tls)
        scheme = "https" if tls else "http"
        return f"{scheme}://127.0.0.1:{server.port}"

    yield _serve

    for server in servers:
        await server.close()


@pytest.fixture
def certificate(tmp_path):
    """Return the files of a certificate nobody trusts, and a TLS context."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "home.example")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("home.example")]), False
        )
        .sign(key, hashes.SHA256())
    )
    cert_file, key_file = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(cert_file, key_file)
    return str(cert_file), str(key_file), context


@pytest.fixture
def sent() -> list[bytes]:
    """Return the audio that the Evolution API server received."""
    return []


@pytest.fixture
def start(hass, serve, certificate, tmp_path, sent):
    """Return a helper that starts Home Assistant's web server and ours."""

    async def _state(request: web.Request) -> web.Response:
        return web.json_response({"instance": {"state": "open"}})

    async def _audio(request: web.Request) -> web.Response:
        sent.append(base64.b64decode((await request.json())["audio"]))
        return web.json_response({})

    async def _start(*views: type[HomeAssistantView], https: bool = False) -> None:
        (tmp_path / "media").mkdir()
        hass.config.media_dirs = {"local": str(tmp_path / "media")}
        hass.config.config_dir = str(tmp_path)
        cert_file, key_file, context = certificate
        config = {"server_port": unused_port()}
        if https:
            config |= {"ssl_certificate": cert_file, "ssl_key": key_file}
        assert await async_setup_component(hass, "http", {"http": config})
        assert hass.http.server_port == config["server_port"]
        assert await async_setup_component(hass, "media_source", {})

        app = web.Application()
        app.router.add_get("/instance/connectionState/main", _state)
        app.router.add_post("/message/sendWhatsAppAudio/main", _audio)
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                "server_url": await serve(app),
                "instance_id": "main",
                "api_key": "key-1",
            },
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        # Last, because no views can be added to a running server.
        for view in views:
            hass.http.register_view(view)
        await serve(hass.http.app, hass.http.server_port, context if https else None)

    return _start


async def _send_audio(hass, media: str) -> None:
    await hass.services.async_call(
        DOMAIN, "send_audio", {"target": "60123", "audio_url": media}, blocking=True
    )


def _resolves_to(url: str):
    return patch(
        "homeassistant.components.media_source.async_resolve_media",
        return_value=PlayMedia(url, "audio/mpeg"),
    )


@pytest.mark.parametrize("https", [False, True], ids=["http", "https"])
@pytest.mark.parametrize(
    "name", ["a.mp3", "front door & é+100%.mp3", "album/song (1).mp3"]
)
async def test_local_media(hass, sent, start, tmp_path, https, name) -> None:
    """A file from the media folder is sent, although it needs a login."""
    await start(https=https)
    path = tmp_path / "media" / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(SOUND)

    await _send_audio(hass, f"{LOCAL}/{name}")

    assert sent == [SOUND]


@pytest.mark.parametrize("https", [False, True], ids=["http", "https"])
async def test_text_to_speech(hass, sent, start, https) -> None:
    """Speech is sent, whatever is in the message."""

    class _Speech(HomeAssistantView):
        """A stand-in for the view of tts, which needs packages of its own."""

        url = "/api/tts_proxy/token.mp3"
        name = "speech"
        requires_auth = False

        async def get(self, request: web.Request) -> web.Response:
            return web.Response(body=SOUND)

    await start(_Speech, https=https)
    media = "media-source://tts/tts.test?message=Dinner's ready, é: 5 > 4!"

    with _resolves_to("/api/tts_proxy/token.mp3") as resolve:
        await _send_audio(hass, media)

    assert resolve.call_args.args[1] == media
    assert sent == [SOUND]


async def test_certificates_of_others_are_checked(
    hass, sent, start, serve, certificate
) -> None:
    """Only Home Assistant's own certificate is accepted unseen."""
    requests = []

    async def _file(request: web.Request) -> web.Response:
        requests.append(request.path)
        return web.Response(body=SOUND)

    class _Redirect(HomeAssistantView):
        url = "/api/elsewhere/a.mp3"
        name = "elsewhere"

        async def get(self, request: web.Request) -> web.Response:
            raise web.HTTPFound(f"{other}/a.mp3")

    app = web.Application()
    app.router.add_get("/a.mp3", _file)
    other = await serve(app, tls=certificate[2])
    await start(_Redirect, https=True)
    # The other server also reports the refused connection.
    asyncio.get_running_loop().set_exception_handler(lambda *_: None)

    for url in (f"{other}/a.mp3", "/api/elsewhere/a.mp3"):
        with _resolves_to(url), pytest.raises(ValueError, match="Could not resolve"):
            await _send_audio(hass, f"{LOCAL}/a.mp3")

    assert requests == []
    assert sent == []


async def test_signature_is_not_logged(hass, start, caplog) -> None:
    """The signed address gives access to the file, so errors leave it out."""
    signed = []

    class _Loop(HomeAssistantView):
        url = "/api/loop/a.mp3"
        name = "loop"

        async def get(self, request: web.Request) -> web.Response:
            signed.append(request.query["authSig"])
            raise web.HTTPFound(request.rel_url)

    await start(_Loop)

    with _resolves_to("/api/loop/a.mp3"), pytest.raises(ValueError) as err:
        await _send_audio(hass, f"{LOCAL}/a.mp3")

    assert signed
    ours = "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("custom_components")
    )
    assert "Error resolving media-source: TooManyRedirects" in ours
    for text in (ours, str(err.value)):
        assert "authSig" not in text
        assert signed[0] not in text
