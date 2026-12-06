from unittest.mock import AsyncMock, MagicMock

import pytest

from mediaflow_proxy.extractors import aniworld, direct_playback
from mediaflow_proxy.extractors.base import ExtractorError, HttpResponse
from mediaflow_proxy.extractors.factory import ExtractorFactory

EPISODE = "https://aniworld.to/anime/dororo/staffel-1/episode-5"
EMBED = "https://voe.example/e/demo"
MANIFEST = "https://cdn.example/hls/media.m3u8"


def reply(url, body="", status=200, headers=None, content=b""):
    return HttpResponse(status, headers or {}, body, content, url)


@pytest.mark.parametrize("legacy_path, dub_available", [(False, True), (True, True), (False, False)])
async def test_episode_prefers_dub_and_preserves_playback_referer(monkeypatch, legacy_path, dub_available):
    html = """
        <button data-provider-name="VOE" data-language-id="2" data-play-url="/r?t=eng"></button>
        <button data-provider-name="VOE" data-language-id="3" data-play-url="/r?t=sub"></button>
        <button data-provider-name="VOE" data-language-id="1" data-play-url="/r?t=dub"></button>
    """
    requested = EPISODE.replace("/anime/", "/anime/stream/") if legacy_path else EPISODE
    redirect = "https://aniworld.to/r?t=dub"
    episode_calls = [reply(EPISODE, html)]
    if not dub_available:
        episode_calls.append(reply(redirect, status=200))
        redirect = "https://aniworld.to/r?t=sub"
    episode_calls.append(reply(redirect, status=302, headers={"location": EMBED}))
    episode = MagicMock()
    episode.__aenter__.return_value = episode
    episode.request = AsyncMock(side_effect=episode_calls)
    player = MagicMock()
    player.__aenter__.return_value = player
    player.check_destination = AsyncMock()
    monkeypatch.setattr(aniworld, "PublicPlayer", MagicMock(side_effect=[episode, player]))

    class Voe:
        def __init__(self, headers):
            assert headers["referer"] == EPISODE

        async def extract(self, url):
            assert url == EMBED
            return {
                "mediaflow_endpoint": "hls_manifest_proxy",
                "request_headers": {"referer": EMBED},
                "destination_url": MANIFEST,
            }

    monkeypatch.setitem(aniworld.PROVIDERS, "voe", (Voe, "hls_manifest_proxy"))
    result = await ExtractorFactory.get_extractor("Aniworld", {}).extract(requested)
    assert result["request_headers"]["referer"] == EMBED
    assert episode.request.await_args_list[0].args == (EPISODE,)
    assert episode.request.await_args.args == (redirect,)
    assert episode.request.await_args.kwargs["headers"]["referer"] == EPISODE
    player.check_destination.assert_awaited_once_with(MANIFEST)


@pytest.mark.parametrize(
    "url", ["https://aniworld.to/anime/dororo", "https://invalid.example/anime/dororo/staffel-1/episode-5"]
)
async def test_episode_rejects_non_episode_inputs(url):
    with pytest.raises(ExtractorError, match="expected an aniworld.to episode"):
        await ExtractorFactory.get_extractor("Aniworld", {}).extract(url)


@pytest.mark.parametrize("failure", [None, "html", "timeout"])
async def test_direct_hls_checks_segment_without_provider_headers(monkeypatch, failure):
    segment = "https://cdn.example/hls/first.ts"
    ts = bytearray(512)
    ts[0] = ts[188] = ts[376] = 0x47
    player = MagicMock()
    player.__aenter__.return_value = player
    player.request = AsyncMock(
        side_effect=[
            reply(MANIFEST, "#EXTM3U\n#EXTINF:5,\nfirst.ts"),
            TimeoutError()
            if failure == "timeout"
            else reply(segment, content=bytes(ts) if not failure else b"x" * 512),
        ]
    )
    monkeypatch.setattr(direct_playback, "PublicPlayer", lambda: player)
    assert await direct_playback.can_redirect_direct(MANIFEST, "hls_manifest_proxy") == (failure is None)
    player.request.assert_any_await(
        segment, headers={"Range": "bytes=0-511"}, prefix_bytes=512, skip_auto_headers={"User-Agent"}
    )


async def test_direct_mp4_requires_real_range_response(monkeypatch):
    url = "https://cdn.example/video.mp4"
    player = MagicMock()
    player.__aenter__.return_value = player
    sample = b"\x00\x00\x00\x20ftyp" + b"x" * 24
    player.request = AsyncMock(
        side_effect=[
            reply(url, content=sample),
            reply(
                url,
                status=206,
                headers={"Content-Range": "bytes 0-31/4096"},
                content=sample,
            ),
        ]
    )
    monkeypatch.setattr(direct_playback, "PublicPlayer", lambda: player)
    assert not await direct_playback.can_redirect_direct(url, "proxy_stream_endpoint")
    assert await direct_playback.can_redirect_direct(url, "proxy_stream_endpoint")


@pytest.mark.parametrize("max_res,direct", [(False, True), (False, False), (True, False)])
async def test_redirect_uses_cached_referer_and_signed_fallback(monkeypatch, max_res, direct):
    from urllib.parse import parse_qs, urlencode, urlsplit

    from fastapi import BackgroundTasks, Request

    from mediaflow_proxy.main import app
    from mediaflow_proxy.routes import extractor as route
    from mediaflow_proxy.schemas import ExtractorURLParams
    from mediaflow_proxy.utils.crypto_utils import EncryptionHandler
    from mediaflow_proxy.utils.http_utils import get_proxy_headers

    cached = {
        "destination_url": MANIFEST,
        "request_headers": {"Referer": EMBED},
        "mediaflow_endpoint": "hls_manifest_proxy",
    }
    probe = AsyncMock(return_value=direct)
    monkeypatch.setattr(route, "can_redirect_direct", probe)
    monkeypatch.setattr(route, "get_cached_extractor_result", AsyncMock(return_value=cached))
    encryption = EncryptionHandler("local-test-key")
    monkeypatch.setattr(route, "encryption_handler", encryption)
    monkeypatch.setattr(route.settings, "api_password", "local-test-key")
    query = {"host": "Aniworld", "d": EPISODE, "redirect_stream": "true", "max_res": str(max_res).lower()}
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "http",
            "router": app.router,
            "path": "/extractor/video",
            "headers": [(b"host", b"test.example")],
            "query_string": urlencode(query).encode(),
        }
    )
    response = await route._extract_url_impl(
        ExtractorURLParams.model_validate(query),
        request,
        BackgroundTasks(),
        get_proxy_headers(request),
    )
    assert response.status_code == 302
    assert response.headers["referrer-policy"] == "no-referrer"
    location = response.headers["location"]
    assert cached["request_headers"] == {"Referer": EMBED}
    if max_res:
        probe.assert_not_awaited()
    else:
        probe.assert_awaited_once_with(MANIFEST, "hls_manifest_proxy")
    if direct:
        assert location == MANIFEST
    else:
        parsed = urlsplit(location)
        assert "/proxy/hls/manifest.m3u8" in parsed.path
        assert "local-test-key" not in location
        token = parse_qs(parsed.query).get("token", [parsed.path.split("/")[1].removeprefix("_token_")])[0]
        payload = encryption.decrypt_data(token, "127.0.0.1")
        assert payload["h_referer"] == EMBED
        assert payload["max_res"] == str(max_res).lower()


def test_media_access_log_omits_query_and_playback_token():
    import logging

    from mediaflow_proxy.main import MediaAccessLogFilter

    for target, path in (
        ("/extractor/video?api_password=fixture", "/extractor/video"),
        ("/_token_fixture/proxy/stream?d=fixture", "/_token_REDACTED/proxy/stream"),
    ):
        record = logging.LogRecord(
            "uvicorn.access",
            logging.INFO,
            "",
            1,
            "%s %s %s %s %s",
            (
                "127.0.0.1",
                "GET",
                target,
                "1.1",
                302,
            ),
            None,
        )
        assert MediaAccessLogFilter().filter(record)
        assert record.args[2] == path
        assert "fixture" not in record.getMessage()
