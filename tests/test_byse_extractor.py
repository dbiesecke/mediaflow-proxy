import base64
import json
from unittest.mock import AsyncMock

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from mediaflow_proxy.extractors.base import ExtractorError
from mediaflow_proxy.extractors.byse import (
    ByseExtractor,
    _decrypt_playback,
    _gr,
    _leading_zero_bits,
    _solve_range,
)


def encoded(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def playback(sources, version=None):
    key = bytes(range(32))
    iv = bytes(range(12))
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


def test_byse_gr_matches_known_vectors():
    # Reference vectors computed with the site's own player bundle.
    assert _gr(b"387b17a03fb08d8034aad6a7c0ed9f1b:5780")[0] == 0xED6DFC77
    assert _gr(b"0668eed8e77184f0ea9c4fea17e0c362:17336")[0] == 0x22C7C8A0
    assert _gr(b"abc:123456")[0] == 0x526EE537
    assert _leading_zero_bits([0, 1]) == 63
    assert _leading_zero_bits([0x0000FFFF]) == 16
    assert _leading_zero_bits([0xFFFFFFFF]) == 0


def test_byse_solve_range_finds_solution():
    # Difficulty 4 has an expected interval of 2 iterations; scan a bit more.
    import queue as queue_module
    import threading

    result_queue = queue_module.Queue()
    stop_event = threading.Event()
    _solve_range(b"unit-test:", 4, 0, 1, 200, result_queue, stop_event)
    solution = result_queue.get_nowait()
    words = _gr(b"unit-test:" + str(solution).encode())
    assert _leading_zero_bits(words) >= 4


@pytest.mark.parametrize(
    "invalid", [{"version": "0"}, {"version": "31"}, {"version": None}, {"iv": "!"}, {"payload": "AAAA"}]
)
def test_byse_reports_invalid_playback_as_extractor_error(invalid):
    with pytest.raises(ExtractorError, match="Byse: invalid"):
        _decrypt_playback({**playback([], version=16), **invalid})


def test_byse_decrypts_playback():
    sources = [{"mime_type": "application/vnd.apple.mpegurl", "url": "https://cdn.example.com/master.m3u8"}]
    data = _decrypt_playback(playback(sources, version=16))
    assert data["sources"] == sources


@pytest.mark.asyncio
async def test_byse_extracts_hls(monkeypatch):
    extractor = ByseExtractor({})
    embed = "https://bysezejataos.com/e/demo"
    frame = "https://frame.example.org/seg/demo"
    sources = [{"mime_type": "application/vnd.apple.mpegurl", "url": "https://cdn.example.com/master.m3u8"}]
    fingerprint = {"token": "fp-token", "viewer_id": "v", "device_id": "d", "confidence": 0.8}

    monkeypatch.setattr(
        extractor,
        "_request_json",
        AsyncMock(
            side_effect=[
                {"embed_frame_url": frame},
                {"captcha_required": True},
            ]
        ),
    )
    monkeypatch.setattr(extractor, "_attest", AsyncMock(return_value=fingerprint))
    monkeypatch.setattr(extractor, "_captcha_token", AsyncMock(return_value="captcha-token"))
    monkeypatch.setattr(extractor, "_playback", AsyncMock(return_value=playback(sources)))

    result = await extractor.extract(embed)

    assert result["destination_url"] == "https://cdn.example.com/master.m3u8"
    assert result["mediaflow_endpoint"] == "hls_manifest_proxy"
    assert result["request_headers"]["referer"] == embed
    extractor._captcha_token.assert_awaited_once_with("https://frame.example.org", "demo", embed, frame, fingerprint)


@pytest.mark.asyncio
async def test_byse_skips_captcha_when_not_required(monkeypatch):
    extractor = ByseExtractor({})
    embed = "https://bysezejataos.com/e/demo"
    sources = [{"mime_type": "application/vnd.apple.mpegurl", "url": "https://cdn.example.com/master.m3u8"}]
    fingerprint = {"token": "fp-token", "viewer_id": "v", "device_id": "d", "confidence": 0.8}

    monkeypatch.setattr(
        extractor,
        "_request_json",
        AsyncMock(
            side_effect=[
                {"embed_frame_url": ""},
                {"captcha_required": False},
            ]
        ),
    )
    monkeypatch.setattr(extractor, "_attest", AsyncMock(return_value=fingerprint))
    monkeypatch.setattr(extractor, "_captcha_token", AsyncMock(return_value="unused"))
    monkeypatch.setattr(extractor, "_playback", AsyncMock(return_value=playback(sources)))

    result = await extractor.extract(embed)

    extractor._captcha_token.assert_not_awaited()
    assert result["destination_url"] == "https://cdn.example.com/master.m3u8"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url", ["https://bysezejataos.com/e/", "https://bysezejataos.com/d/demo", "http://bysezejataos.com/e/demo"]
)
async def test_byse_rejects_invalid_url(url):
    with pytest.raises(ExtractorError, match="Byse: invalid embed URL"):
        await ByseExtractor({}).extract(url)
