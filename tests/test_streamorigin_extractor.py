import json
from unittest.mock import AsyncMock

import pytest

from mediaflow_proxy.extractors.base import ExtractorError, HttpResponse
from mediaflow_proxy.extractors.streamorigin import StreamOriginExtractor


def page(data: dict) -> HttpResponse:
    body = f'<html><script id="so-play" type="application/json">{json.dumps({"data": data}).replace(chr(34), "&quot;")}</script></html>'
    return HttpResponse(200, {}, body, body.encode(), "https://embedorigin.cc/e/demo")


@pytest.mark.asyncio
async def test_streamorigin_uses_direct_hls(monkeypatch):
    extractor = StreamOriginExtractor({})
    request = AsyncMock(
        return_value=page({"hls": "https://cdn.example.com/master.m3u8", "mp4": "", "ad": "token", "file_code": "demo"})
    )
    monkeypatch.setattr(extractor, "_make_request", request)

    result = await extractor.extract("https://embedorigin.cc/e/demo")

    request.assert_awaited_once_with("https://embedorigin.cc/e/demo")
    assert result["destination_url"] == "https://cdn.example.com/master.m3u8"
    assert result["mediaflow_endpoint"] == "hls_manifest_proxy"


@pytest.mark.asyncio
async def test_streamorigin_follows_ad_gate(monkeypatch):
    extractor = StreamOriginExtractor({})
    request = AsyncMock(
        side_effect=[
            page({"hls": "", "mp4": "", "ad": "signed-token", "file_code": "demo"}),
            page({"hls": "https://cdn.example.com/master.m3u8", "mp4": "", "ad": "signed-token", "file_code": "demo"}),
        ]
    )
    monkeypatch.setattr(extractor, "_make_request", request)

    result = await extractor.extract("https://embedorigin.cc/e/demo")

    assert request.await_count == 2
    assert request.await_args.args[0] == "https://embedorigin.cc/e/demo?ad=signed-token"
    assert result["destination_url"] == "https://cdn.example.com/master.m3u8"
    assert result["mediaflow_endpoint"] == "hls_manifest_proxy"


@pytest.mark.asyncio
async def test_streamorigin_rejects_missing_config(monkeypatch):
    extractor = StreamOriginExtractor({})
    body = "<html><body>empty</body></html>"
    request = AsyncMock(return_value=HttpResponse(200, {}, body, body.encode(), "https://embedorigin.cc/e/demo"))
    monkeypatch.setattr(extractor, "_make_request", request)

    with pytest.raises(ExtractorError, match="StreamOrigin: player configuration missing"):
        await extractor.extract("https://embedorigin.cc/e/demo")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url", ["https://embedorigin.cc/e/", "https://other.org/e/demo", "http://embedorigin.cc/e/demo"]
)
async def test_streamorigin_rejects_invalid_url(url):
    with pytest.raises(ExtractorError, match="StreamOrigin: invalid embed URL"):
        await StreamOriginExtractor({}).extract(url)
