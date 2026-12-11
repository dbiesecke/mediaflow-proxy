import base64
import json
from unittest.mock import AsyncMock

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from mediaflow_proxy.extractors.base import ExtractorError, HttpResponse
from mediaflow_proxy.extractors.filemoon import FileMoonExtractor, _decrypt_playback


def encoded(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def playback(version=None):
    key = bytes(range(32))
    iv = bytes(range(12))
    sources = [{"mime_type": "application/vnd.apple.mpegurl", "url": "https://cdn.example.com/master.m3u8"}]
    parts = [encoded(key[:16]), encoded(key[16:])]
    if version is not None:
        parts = [encoded(b"decoy" * 4) for _ in range(30)]
        parts[version - 1], parts[-version] = encoded(key[:16]), encoded(key[16:])
    return {
        "version": str(version) if version is not None else None,
        "key_parts": parts,
        "iv": encoded(iv),
        "payload": encoded(AESGCM(key).encrypt(iv, json.dumps({"sources": sources}).encode(), None)),
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("version", [None, 1, 16, 30])
async def test_filemoon_extracts_legacy_and_indexed_playback(monkeypatch, version):
    embed = "https://filemoon.to/e/demo"
    api = "https://filemoon.to/api/videos/demo"
    body = json.dumps({"playback": playback(version)})
    extractor = FileMoonExtractor({})
    request = AsyncMock(return_value=HttpResponse(200, {}, body, body.encode(), api))
    monkeypatch.setattr(extractor, "_make_request", request)

    result = await extractor.extract(embed)

    request.assert_awaited_once_with(api, headers={"Referer": embed})
    assert result["destination_url"] == "https://cdn.example.com/master.m3u8"
    assert result["mediaflow_endpoint"] == "hls_manifest_proxy"
    assert result["request_headers"]["referer"] == embed


@pytest.mark.parametrize(
    "invalid", [{"version": "0"}, {"version": "31"}, {"version": None}, {"iv": "!"}, {"payload": "AAAA"}]
)
def test_filemoon_reports_invalid_playback_as_extractor_error(invalid):
    with pytest.raises(ExtractorError, match="FileMoon: invalid"):
        _decrypt_playback({**playback(16), **invalid})
