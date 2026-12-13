import base64
import json
from unittest.mock import AsyncMock

import pytest

from mediaflow_proxy.extractors.base import ExtractorError, HttpResponse
from mediaflow_proxy.extractors.streamcash import StreamCashExtractor


def page(config: dict) -> HttpResponse:
    body = f"<html><script>window.__videoId='demo';</script><script>window.__PCr='{base64.b64encode(json.dumps(config).encode()).decode()}';</script></html>"
    return HttpResponse(200, {}, body, body.encode(), "https://streamcash.to/embed/demo")


@pytest.mark.asyncio
async def test_streamcash_extracts_hls(monkeypatch):
    extractor = StreamCashExtractor({})
    request = AsyncMock(
        return_value=page(
            {"vid": "demo", "src": "https://cdn.streamcash.to/videos/demo/index.m3u8", "typ": "application/x-mpegURL"}
        )
    )
    monkeypatch.setattr(extractor, "_make_request", request)

    result = await extractor.extract("https://streamcash.to/embed/demo")

    request.assert_awaited_once_with("https://streamcash.to/embed/demo")
    assert result["destination_url"] == "https://cdn.streamcash.to/videos/demo/index.m3u8"
    assert result["mediaflow_endpoint"] == "hls_manifest_proxy"
    assert result["request_headers"]["referer"] == "https://streamcash.to/embed/demo"


@pytest.mark.asyncio
async def test_streamcash_rejects_missing_config(monkeypatch):
    extractor = StreamCashExtractor({})
    body = "<html><script>window.__videoId='demo';</script></html>"
    monkeypatch.setattr(
        extractor,
        "_make_request",
        AsyncMock(return_value=HttpResponse(200, {}, body, body.encode(), "https://streamcash.to/embed/demo")),
    )

    with pytest.raises(ExtractorError, match="StreamCash: player configuration missing"):
        await extractor.extract("https://streamcash.to/embed/demo")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url", ["https://streamcash.to/embed/", "https://streamcash.to/watch/demo", "http://streamcash.to/embed/demo"]
)
async def test_streamcash_rejects_invalid_url(url):
    with pytest.raises(ExtractorError, match="StreamCash: invalid embed URL"):
        await StreamCashExtractor({}).extract(url)
