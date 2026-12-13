from unittest.mock import AsyncMock

import pytest

from mediaflow_proxy.extractors.base import ExtractorError, HttpResponse
from mediaflow_proxy.extractors.peestream import PeestreamExtractor


def page(stok="1797191447.7a6c813438ad778a.b0442498955ce2de908662a8174bf2cdafe372dd", msg=193325) -> HttpResponse:
    body = f'<html><script>var STOK = "{stok}"; var MSG_ID = {msg}; var VID_DURS = [];</script></html>'
    return HttpResponse(200, {}, body, body.encode(), "https://peeplayer.com/e/demo")


@pytest.mark.asyncio
async def test_peestream_builds_native_playlist_url(monkeypatch):
    extractor = PeestreamExtractor({})
    request = AsyncMock(return_value=page())
    monkeypatch.setattr(extractor, "_make_request", request)

    result = await extractor.extract("https://peeplayer.com/e/demo")

    request.assert_awaited_once_with("https://peeplayer.com/e/demo")
    assert result["destination_url"] == (
        "https://peeplayer.com/m/193325/native.m3u8"
        "?t=1797191447.7a6c813438ad778a.b0442498955ce2de908662a8174bf2cdafe372dd"
    )
    assert result["mediaflow_endpoint"] == "hls_manifest_proxy"
    assert result["request_headers"]["referer"] == "https://peeplayer.com/e/demo"


@pytest.mark.asyncio
async def test_peestream_rejects_missing_session(monkeypatch):
    extractor = PeestreamExtractor({})
    body = "<html><body>empty</body></html>"
    request = AsyncMock(return_value=HttpResponse(200, {}, body, body.encode(), "https://peeplayer.com/e/demo"))
    monkeypatch.setattr(extractor, "_make_request", request)

    with pytest.raises(ExtractorError, match="Peestream: missing or invalid player session"):
        await extractor.extract("https://peeplayer.com/e/demo")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url", ["https://peeplayer.com/e/", "https://peeplayer.com/embed/demo", "http://peeplayer.com/e/demo"]
)
async def test_peestream_rejects_invalid_url(url):
    with pytest.raises(ExtractorError, match="Peestream: invalid embed URL"):
        await PeestreamExtractor({}).extract(url)
