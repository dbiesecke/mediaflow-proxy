import json
from unittest.mock import AsyncMock

import pytest

from mediaflow_proxy.extractors.base import ExtractorError, HttpResponse
from mediaflow_proxy.extractors.contentst import ContentStExtractor


def page(config: dict) -> HttpResponse:
    body = f'<html><script type="application/json" id="pcfg">{json.dumps(config)}</script></html>'
    return HttpResponse(200, {}, body, body.encode(), "https://content.st/e/demo")


def check_response(src: str) -> HttpResponse:
    body = json.dumps({"ok": True, "src": src})
    return HttpResponse(200, {}, body, body.encode(), "https://content.st/x/k/demo")


@pytest.mark.asyncio
async def test_contentst_uses_src_directly_without_check(monkeypatch):
    extractor = ContentStExtractor({})
    request = AsyncMock(
        return_value=page(
            {
                "id": "demo",
                "src": "https://cdn.content.st/demo.m3u8",
                "typ": "application/x-mpegURL",
                "needCheck": False,
            }
        )
    )
    monkeypatch.setattr(extractor, "_make_request", request)

    result = await extractor.extract("https://content.st/e/demo")

    request.assert_awaited_once_with("https://content.st/e/demo")
    assert result["destination_url"] == "https://cdn.content.st/demo.m3u8"
    assert result["mediaflow_endpoint"] == "hls_manifest_proxy"


@pytest.mark.asyncio
async def test_contentst_runs_player_check(monkeypatch):
    extractor = ContentStExtractor({})
    embed = "https://content.st/e/demo"
    plan = {"mode": "none"}
    request = AsyncMock(
        side_effect=[
            page({"id": "demo", "src": None, "typ": "application/x-mpegURL", "needCheck": True, "plan": plan}),
            check_response("https://cdn.content.st/_t/token/s/demo/demo.m3u8"),
        ]
    )
    monkeypatch.setattr(extractor, "_make_request", request)

    result = await extractor.extract(embed)

    assert request.await_count == 2
    check_call = request.await_args
    assert check_call.args[0] == "https://content.st/x/k/demo"
    assert check_call.kwargs["method"] == "POST"
    body = json.loads(check_call.kwargs["data"])
    assert body["bc"] == ""
    assert body["pd"]  # SHA-256 proof of the ad plan is present
    assert result["destination_url"] == "https://cdn.content.st/_t/token/s/demo/demo.m3u8"
    assert result["mediaflow_endpoint"] == "hls_manifest_proxy"


@pytest.mark.asyncio
async def test_contentst_rejects_failed_check(monkeypatch):
    extractor = ContentStExtractor({})
    body = json.dumps({"ok": False, "reason": "adblock"})
    request = AsyncMock(
        side_effect=[
            page({"id": "demo", "src": None, "typ": "application/x-mpegURL", "needCheck": True, "plan": None}),
            HttpResponse(200, {}, body, body.encode(), "https://content.st/x/k/demo"),
        ]
    )
    monkeypatch.setattr(extractor, "_make_request", request)

    with pytest.raises(ExtractorError, match="ContentSt: the player check did not pass"):
        await extractor.extract("https://content.st/e/demo")


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["https://content.st/e/", "https://content.st/x/demo", "http://content.st/e/demo"])
async def test_contentst_rejects_invalid_url(url):
    with pytest.raises(ExtractorError, match="ContentSt: invalid embed or watch URL"):
        await ContentStExtractor({}).extract(url)
