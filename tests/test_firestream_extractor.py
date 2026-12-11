import json
from unittest.mock import AsyncMock

import pytest

from mediaflow_proxy.extractors.base import ExtractorError, HttpResponse
from mediaflow_proxy.extractors.factory import ExtractorFactory

PAGE_URL = "https://firefreestream.space/e/demo"
RESOLVE_URL = "https://firefreestream.space/api/videos/demo/resolve"
PAGE_HTML = '<html><head><script id="token-blob" type="text/plain">blob-token</script></head></html>'


def reply(url, text="", status=200, headers=None):
    return HttpResponse(status, headers or {}, text, text.encode(), url)


def extractor():
    return ExtractorFactory.get_extractor("FireStream", {})


@pytest.mark.parametrize(
    ("signed", "expected", "endpoint"),
    [
        (
            "/playback/abc123/hd/video.m3u8",
            "https://firefreestream.space/playback/abc123/hd/video.m3u8",
            "hls_manifest_proxy",
        ),
        (
            "https://cdn.example.com/abs/video.m3u8",
            "https://cdn.example.com/abs/video.m3u8",
            "hls_manifest_proxy",
        ),
        (
            "/playback/abc123/sd/video.mp4",
            "https://firefreestream.space/playback/abc123/sd/video.mp4",
            "proxy_stream_endpoint",
        ),
    ],
)
async def test_firestream_resolves_relative_signed_url(monkeypatch, signed, expected, endpoint):
    extractor_obj = extractor()
    request = AsyncMock(
        side_effect=[
            reply(PAGE_URL, PAGE_HTML),
            reply(RESOLVE_URL, json.dumps({"playbackFormat": "hls", "signedVideoUrl": signed})),
        ]
    )
    monkeypatch.setattr(extractor_obj, "_make_request", request)

    result = await extractor_obj.extract(PAGE_URL)

    assert result["destination_url"] == expected
    assert result["mediaflow_endpoint"] == endpoint
    assert result["request_headers"]["referer"] == PAGE_URL
    assert result["request_headers"]["origin"] == "https://firefreestream.space"
    request.assert_any_await(
        RESOLVE_URL,
        method="POST",
        headers={"referer": PAGE_URL, "origin": "https://firefreestream.space"},
        json={"blob": "blob-token"},
        allow_redirects=False,
    )


@pytest.mark.parametrize("signed", ["/playback/abc123/hd/video.avi", "/playback/abc123/video"])
async def test_firestream_rejects_unsupported_relative_media(monkeypatch, signed):
    extractor_obj = extractor()
    request = AsyncMock(
        side_effect=[
            reply(PAGE_URL, PAGE_HTML),
            reply(RESOLVE_URL, json.dumps({"playbackFormat": "hls", "signedVideoUrl": signed})),
        ]
    )
    monkeypatch.setattr(extractor_obj, "_make_request", request)

    with pytest.raises(ExtractorError, match="no supported media"):
        await extractor_obj.extract(PAGE_URL)
