from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from mediaflow_proxy.extractors.base import ExtractorError, HttpResponse
from mediaflow_proxy.extractors.factory import ExtractorFactory
from mediaflow_proxy.extractors.public_player import PublicPlayer
from mediaflow_proxy.extractors.sx import SX_BLOCKED_DOMAINS
from mediaflow_proxy.extractors.voe import VoeExtractor


EPISODE = "https://serienstream.to/serie/example/staffel-1/episode-5"
PLAYER = "https://serienstream.to/r"
VOE = "https://voe.example/e/demo"
MIRROR = "https://rotating-mirror.example/e/demo"
VIDOZA = "https://vidoza.net/embed-demo.html"
HLS = "https://media.example/master.m3u8"
MP4 = "https://demo.cloudflarestorage.example/video.mp4"


def response(url, text, status=200, headers=None):
    return HttpResponse(status, headers or {}, text, text.encode(), url)


@pytest.mark.parametrize(
    "mode",
    [
        "voe-first",
        "voe-inline-script",
        "fallback",
        "explicit",
        "mp4",
        "missing",
        "challenge",
        "german-ordered",
        "german-sub",
        "german-no-downgrade",
    ],
)
async def test_sx_provider_selection(monkeypatch, mode):
    # Blocked rows precede the eligible fallback, including one in the same language.
    episode_html = """
        <meta name="csrf-token" content="session-csrf">
        <button class="link-box" data-provider-name="Streamtape" data-language-id="1" data-play-url="/r?t=other"></button>
        <button class="link-box" data-provider-name="Doodstream" data-language-id="1" data-play-url="/r?t=dood"></button>
        <button class="link-box" data-provider-name="PlayMogo" data-language-id="1" data-play-url="/r?t=playmogo"></button>
        <button class="link-box" data-provider-name="Vidoza" data-language-id="1" data-play-url="/r?t=vidoza"></button>
        <button class="link-box" data-provider-name="VOE" data-language-id="1" data-play-url="/r?t=voe"></button>
    """
    if mode == "challenge":
        episode_html += '<div class="cf-turnstile" data-sitekey="fixture"></div>'
    if mode.startswith("german-"):
        voe_label = "Englisch" if mode == "german-sub" else "Deutsch"
        vidoza_label = "Deutsch" if mode == "german-ordered" else "Ger Sub"
        episode_html = episode_html.replace(
            'data-provider-name="VOE"', f'data-provider-name="VOE" data-language-label="{voe_label}"'
        ).replace('data-provider-name="Vidoza"', f'data-provider-name="Vidoza" data-language-label="{vidoza_label}"')

    async def episode_request(url, **kwargs):
        if url == EPISODE:
            return response(url, episode_html)
        assert url == PLAYER
        assert kwargs["method"] == "POST"
        assert kwargs["allow_redirects"] is False
        assert kwargs["headers"]["origin"] == "https://serienstream.to"
        assert kwargs["headers"]["referer"] == EPISODE
        assert kwargs["data"]["_token"] == "session-csrf"
        hoster = kwargs["data"]["t"]
        assert hoster in {"voe", "vidoza"}
        if hoster == "voe":
            return response(url, f'<iframe src="{VOE}"></iframe>')
        return response(url, "", status=302, headers={"Location": VIDOZA})

    async def player_request(url, method, headers):
        assert "cookie" not in headers
        if url == VOE:
            assert headers["referer"] == EPISODE
            return response(url, f"window.location.href = '{MIRROR}'")
        if url == MIRROR:
            assert headers["referer"] == EPISODE
            if mode in {"fallback", "german-no-downgrade"}:
                return response(url, "Player unavailable")
            if mode == "voe-inline-script":
                return response(
                    url,
                    '<script type="application/json"> [ "encoded" ] </script>'
                    '<script>initializePlayer();</script><script defer src="/loader.a40897e.js"></script>',
                )
            return response(url, '<script type="application/json">["encoded"]</script><script src="/decode.js">')
        if url in {"https://rotating-mirror.example/decode.js", "https://rotating-mirror.example/loader.a40897e.js"}:
            assert headers["referer"] == MIRROR
            return response(url, "const luts = ['!!']")
        assert url == VIDOZA
        return response(url, f'file:"{MP4}",res:"720p"')

    episode_session = MagicMock()
    episode_session.__aenter__.return_value = episode_session
    episode_session.request = AsyncMock(side_effect=episode_request)
    player_session = MagicMock()
    player_session.__aenter__.return_value = player_session
    player_session.request = AsyncMock(side_effect=player_request)
    player_session.check_destination = AsyncMock()
    sessions = MagicMock(side_effect=[episode_session, player_session])
    monkeypatch.setattr("mediaflow_proxy.extractors.sx.PublicPlayer", sessions)
    monkeypatch.setattr(VoeExtractor, "voe_decode", staticmethod(lambda *_: {"source": HLS}))

    extractor = ExtractorFactory.get_extractor("sx", {"cookie": "caller-session", "referer": "https://caller.example"})
    if mode in {"missing", "challenge"}:
        provider = "Vidmoly" if mode == "missing" else None
        message = "requested provider vidmoly missing" if provider else "requires an interactive challenge"
        with pytest.raises(ExtractorError, match=message):
            await extractor.extract(EPISODE, provider=provider)
        episode_session.request.assert_awaited_once()
        player_session.request.assert_not_awaited()
        return

    if mode.startswith("german-"):
        options = {"language": "de-preferred", "providers": ["vidoza", "voe"]}
        if mode == "german-no-downgrade":
            with pytest.raises(ExtractorError, match="voe:"):
                await extractor.extract(EPISODE, **options)
            assert [call.kwargs["data"]["t"] for call in episode_session.request.await_args_list[1:]] == ["voe"]
            return
        result = await extractor.extract(EPISODE, **options)
        assert result["sx_language"] == ("de" if mode == "german-ordered" else "de-sub")
    else:
        result = await extractor.extract(
            EPISODE, provider="ViDoZa" if mode == "explicit" else None, extension="mp4" if mode == "mp4" else None
        )
    requests = [call.kwargs["data"]["t"] for call in episode_session.request.await_args_list[1:]]
    if mode in {"voe-first", "voe-inline-script"}:
        assert requests == ["voe"]
        assert result["destination_url"] == HLS
        assert result["mediaflow_endpoint"] == "hls_manifest_proxy"
        assert result["request_headers"]["referer"] == MIRROR
    else:
        assert requests == (["voe", "vidoza"] if mode == "fallback" else ["vidoza"])
        assert result["destination_url"] == MP4
        assert result["mediaflow_endpoint"] == "proxy_stream_endpoint"
    player_session.check_destination.assert_awaited_once_with(result["destination_url"])
    sessions.assert_any_call(keep_cookies=True)
    sessions.assert_any_call(blocked_domains=SX_BLOCKED_DOMAINS)


@pytest.mark.parametrize(
    ("provider", "embed", "body", "destination", "endpoint"),
    [
        ("Vidoza", VIDOZA, f'file:"{MP4}",res:"720p"', MP4, "proxy_stream_endpoint"),
        (
            "Vidmoly",
            "https://vidmoly.example/embed-demo.html",
            f'sources: [{{file:"{HLS}"}}]',
            HLS,
            "hls_manifest_proxy",
        ),
    ],
)
async def test_sx_extracts_other_player_formats(monkeypatch, provider, embed, body, destination, endpoint):
    episode = MagicMock()
    episode.__aenter__.return_value = episode
    episode.request = AsyncMock(
        return_value=response(
            EPISODE, f'<div class="link-box" data-provider-name="{provider}" data-auto-embed="{embed}">'
        )
    )
    player = MagicMock()
    player.__aenter__.return_value = player
    player.request = AsyncMock(side_effect=lambda url, *_: response(url, body if url == embed else "#EXTM3U\n"))
    player.check_destination = AsyncMock()
    monkeypatch.setattr("mediaflow_proxy.extractors.sx.PublicPlayer", MagicMock(side_effect=[episode, player]))

    result = await ExtractorFactory.get_extractor("sx", {}).extract(EPISODE, provider=provider)

    assert result["destination_url"] == destination
    assert result["mediaflow_endpoint"] == endpoint
    assert "cookie" not in {name.lower() for name in result["request_headers"]}
    episode.request.assert_awaited_once()
    player.check_destination.assert_awaited_once_with(destination)


@pytest.mark.parametrize("provider", ["Streamtape", "DOODSTREAM", "doodestream", "PlayMogo"])
async def test_sx_rejects_blocked_provider_before_fetching(monkeypatch, provider):
    player = MagicMock()
    monkeypatch.setattr("mediaflow_proxy.extractors.sx.PublicPlayer", player)
    with pytest.raises(ExtractorError, match="is blocked for sx"):
        await ExtractorFactory.get_extractor("sx", {}).extract(EPISODE, provider=provider)
    with pytest.raises(ExtractorError, match="blocked"):
        await ExtractorFactory.get_extractor("sx", {}).extract(EPISODE, providers=["voe", provider])
    with pytest.raises(ExtractorError, match="unsupported language"):
        await ExtractorFactory.get_extractor("sx", {}).extract(EPISODE, language="en")
    player.assert_not_called()


async def test_sx_language_redirect_keeps_proxy_and_signed_referer(monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    from fastapi import BackgroundTasks, Request

    from mediaflow_proxy.main import app
    from mediaflow_proxy.routes import extractor as route
    from mediaflow_proxy.schemas import ExtractorURLParams
    from mediaflow_proxy.utils.crypto_utils import EncryptionHandler
    from mediaflow_proxy.utils.http_utils import get_proxy_headers

    cached = {
        "destination_url": HLS,
        "request_headers": {"Referer": MIRROR},
        "mediaflow_endpoint": "hls_manifest_proxy",
        "sx_language": "de",
        "query_params": {},
    }
    direct = AsyncMock(return_value=False)
    monkeypatch.setattr(route, "can_redirect_direct", direct)
    monkeypatch.setattr(route, "get_cached_extractor_result", AsyncMock(return_value=cached))
    encryption = EncryptionHandler("local-test-key")
    monkeypatch.setattr(route, "encryption_handler", encryption)
    monkeypatch.setattr(route.settings, "api_password", "local-test-key")
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "https",
            "router": app.router,
            "path": "/extractor/video",
            "headers": [(b"host", b"test.example")],
            "query_string": b"",
        }
    )
    params = ExtractorURLParams.model_validate(
        {"host": "sx", "d": EPISODE, "redirect_stream": True, "extra_params": {"language": "de-preferred"}}
    )
    response = await route._extract_url_impl(params, request, BackgroundTasks(), get_proxy_headers(request))

    assert response.status_code == 302
    # Language is now passed inside the encrypted token instead of header
    location = urlsplit(response.headers["location"])
    assert location.netloc == "test.example"
    token, route_path = location.path.lstrip("/").split("/", 1)
    assert route_path == "proxy/hls/manifest.m3u8"
    decrypted = encryption.decrypt_data(token.removeprefix("_token_"), "127.0.0.1")
    assert decrypted["h_referer"] == MIRROR
    assert decrypted.get("sx_language") == "de"
    direct.assert_not_awaited()


@pytest.mark.parametrize(
    ("status", "headers", "error"),
    [
        (302, {"Location": "https://127.0.0.1/private"}, "non-public address"),
        (302, {"Location": "https://embed.playmogo.com/e/demo"}, "is blocked for sx"),
        (302, {"Location": "https://streamtape.com/e/demo"}, "is blocked for sx"),
        (403, {"cf-mitigated": "challenge"}, "requires an interactive challenge"),
    ],
)
async def test_public_player_stops_before_internal_redirect_or_challenge(monkeypatch, status, headers, error):
    request = MagicMock()
    request.return_value.__aenter__.return_value = MagicMock(status=status, headers=headers, url=VOE)
    monkeypatch.setattr(aiohttp.ClientSession, "request", request)

    async with PublicPlayer(blocked_domains=SX_BLOCKED_DOMAINS) as player:
        with pytest.raises(ExtractorError, match=error):
            await player.request(VOE)
        with pytest.raises(ExtractorError, match="non-public address"):
            await player.check_destination("https://localhost/player")
    request.assert_called_once()
