import asyncio
import base64
import binascii
import json
import os
import queue
import re
import secrets
import time
import multiprocessing
from urllib.parse import urlparse

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from mediaflow_proxy.extractors.base import BaseExtractor, ExtractorError

# In-process caches. The attestation token is valid for a few minutes and the
# captcha token for ~30 minutes, so repeated extractions of the same video
# (cache refreshes included) skip the expensive parts. Each gunicorn worker
# keeps its own cache; that is fine because the proof-of-work is what it is.
_ATTEST_CACHE: dict[tuple[str, str], tuple[float, dict]] = {}
_CAPTCHA_CACHE: dict[tuple[str, str], tuple[float, str]] = {}

_M32 = 0xFFFFFFFF
_LR = 2654435761
_HR = 2246822519


def _b64url_decode(value: str) -> bytes:
    try:
        return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ExtractorError("Byse: invalid base64url data") from exc


def _decrypt_playback(playback: dict) -> dict:
    """Decode and authenticate the Byse player response (AES-GCM, key_parts)."""
    key_parts = playback.get("key_parts")
    version = playback.get("version")
    if not isinstance(key_parts, list) or not key_parts or len(key_parts) > 30:
        raise ExtractorError("Byse: invalid playback key parts")
    if len(key_parts) == 30:
        position = str(version)
        if not (len(position) <= 2 and position.isascii() and position.isdecimal()):
            raise ExtractorError("Byse: invalid playback key version")
        index = int(position) - 1
        if not 0 <= index < len(key_parts):
            raise ExtractorError("Byse: invalid playback key version")
        key_parts = [key_parts[index], key_parts[-index - 1]]
    if any(not isinstance(part, str) or not part or len(part) > 44 for part in key_parts):
        raise ExtractorError("Byse: invalid playback key parts")
    key = b"".join(_b64url_decode(part) for part in key_parts)
    if len(key) not in (16, 24, 32):
        raise ExtractorError("Byse: invalid playback key length")
    try:
        plaintext = AESGCM(key).decrypt(_b64url_decode(playback["iv"]), _b64url_decode(playback["payload"]), None)
        data = json.loads(plaintext)
    except (ValueError, TypeError, KeyError, InvalidTag) as exc:
        raise ExtractorError("Byse: invalid encrypted playback data") from exc
    if not isinstance(data, dict):
        raise ExtractorError("Byse: invalid playback response")
    return data


# ---------------------------------------------------------------------------
# Proof-of-work: the embed captcha challenge is solved by finding a counter
# whose hash (Byse's own "sha256-leading-zero-bits" construct) has at least
# `difficulty` leading zero bits across its eight output words.
# ---------------------------------------------------------------------------


def _gr(data: bytes) -> list[int]:
    """Byse's custom 256-bit hash, transcribed from their player bundle."""
    e0, e1, e2, e3 = 1779033703, 3144134277, 1013904242, 2773480762
    for b in data:
        e0 = (e0 + b) & _M32
        e0 = ((e0 << 7) | (e0 >> 25)) & _M32
        e0 = (e0 + e1) & _M32
        e3 = ((e3 ^ e0) << 16 | (e3 ^ e0) >> 16) & _M32
        e2 = (e2 + e3) & _M32
        e1 = ((e1 ^ e2) << 12 | (e1 ^ e2) >> 20) & _M32
        e0 = (e0 + e1) & _M32
        e3 = ((e3 ^ e0) << 8 | (e3 ^ e0) >> 24) & _M32
        e2 = (e2 + e3) & _M32
        e1 = ((e1 ^ e2) << 7 | (e1 ^ e2) >> 25) & _M32
    for _ in range(8):
        e0 = (e0 + e1) & _M32
        e3 = ((e3 ^ e0) << 16 | (e3 ^ e0) >> 16) & _M32
        e2 = (e2 + e3) & _M32
        e1 = ((e1 ^ e2) << 12 | (e1 ^ e2) >> 20) & _M32
        e0 = (e0 + e1) & _M32
        e3 = ((e3 ^ e0) << 8 | (e3 ^ e0) >> 24) & _M32
        e2 = (e2 + e3) & _M32
        e1 = ((e1 ^ e2) << 7 | (e1 ^ e2) >> 25) & _M32
    r = [0] * 512
    for i in range(512):
        e0 = (e0 + e1) & _M32
        e3 = ((e3 ^ e0) << 16 | (e3 ^ e0) >> 16) & _M32
        e2 = (e2 + e3) & _M32
        e1 = ((e1 ^ e2) << 12 | (e1 ^ e2) >> 20) & _M32
        e0 = (e0 + e1) & _M32
        e3 = ((e3 ^ e0) << 8 | (e3 ^ e0) >> 24) & _M32
        e2 = (e2 + e3) & _M32
        e1 = ((e1 ^ e2) << 7 | (e1 ^ e2) >> 25) & _M32
        r[i] = e0 ^ e2
    for _ in range(2):
        for s in range(511):
            a = r[s] & 511
            c = (r[s] + r[a]) & _M32
            c = ((c << 13) | (c >> 19)) & _M32
            c = (c ^ ((r[s + 1] * _LR) & _M32)) & _M32
            r[s] = c
            e0 = (e0 ^ c) & _M32
            e0 = (e0 + e1) & _M32
            e3 = ((e3 ^ e0) << 16 | (e3 ^ e0) >> 16) & _M32
            e2 = (e2 + e3) & _M32
            e1 = ((e1 ^ e2) << 12 | (e1 ^ e2) >> 20) & _M32
            e0 = (e0 + e1) & _M32
            e3 = ((e3 ^ e0) << 8 | (e3 ^ e0) >> 24) & _M32
            e2 = (e2 + e3) & _M32
            e1 = ((e1 ^ e2) << 7 | (e1 ^ e2) >> 25) & _M32
        a = r[511] & 511
        c = (r[511] + r[a]) & _M32
        c = ((c << 13) | (c >> 19)) & _M32
        c = (c ^ ((r[0] * _LR) & _M32)) & _M32
        r[511] = c
        e0 = (e0 ^ c) & _M32
        e0 = (e0 + e1) & _M32
        e3 = ((e3 ^ e0) << 16 | (e3 ^ e0) >> 16) & _M32
        e2 = (e2 + e3) & _M32
        e1 = ((e1 ^ e2) << 12 | (e1 ^ e2) >> 20) & _M32
        e0 = (e0 + e1) & _M32
        e3 = ((e3 ^ e0) << 8 | (e3 ^ e0) >> 24) & _M32
        e2 = (e2 + e3) & _M32
        e1 = ((e1 ^ e2) << 7 | (e1 ^ e2) >> 25) & _M32
    n = [0] * 8
    for i in range(8):
        e0 = (e0 + e1) & _M32
        e3 = ((e3 ^ e0) << 16 | (e3 ^ e0) >> 16) & _M32
        e2 = (e2 + e3) & _M32
        e1 = ((e1 ^ e2) << 12 | (e1 ^ e2) >> 20) & _M32
        e0 = (e0 + e1) & _M32
        e3 = ((e3 ^ e0) << 8 | (e3 ^ e0) >> 24) & _M32
        e2 = (e2 + e3) & _M32
        e1 = ((e1 ^ e2) << 7 | (e1 ^ e2) >> 25) & _M32
        s0 = e0
        base = i * 64
        for c in range(64):
            d = r[base + c]
            s0 = (s0 + d) & _M32
            s0 = ((s0 << 5) | (s0 >> 27)) & _M32
            s0 = (s0 ^ ((d * _HR) & _M32)) & _M32
        n[i] = s0 ^ e2
    return n


def _leading_zero_bits(words: list[int]) -> int:
    total = 0
    for word in words:
        if word == 0:
            total += 32
            continue
        return total + (32 - word.bit_length())
    return total


def _solve_range(
    nonce_prefix: bytes, difficulty: int, start: int, step: int, limit: int, result_queue, stop_event
) -> None:
    """Worker process: try counters start, start+step, ... until one passes or the range ends."""
    counter = start
    checked = 0
    while counter < limit:
        if stop_event.is_set():
            return
        if _leading_zero_bits(_gr(nonce_prefix + str(counter).encode())) >= difficulty:
            if not stop_event.is_set():
                result_queue.put(counter)
            return
        counter += step
        checked += 1
        if checked % 512 == 0 and stop_event.is_set():
            return


def _solve_range_worker(
    nonce_prefix: bytes, difficulty: int, start: int, step: int, limit: int, result_queue, stop_event
) -> None:
    """Top-level picklable entry point used by the spawn context."""
    _solve_range(nonce_prefix, difficulty, start, step, limit, result_queue, stop_event)


def _solve_range_thread(nonce_prefix: bytes, difficulty: int, limit: int, budget: float) -> int:
    """Single-threaded fallback solver used when process spawning is unavailable."""
    deadline = time.monotonic() + budget
    counter = 0
    while counter < limit and time.monotonic() < deadline:
        if _leading_zero_bits(_gr(nonce_prefix + str(counter).encode())) >= difficulty:
            return counter
        counter += 1
    raise ExtractorError("Byse: proof-of-work timed out")


class ByseExtractor(BaseExtractor):
    async def extract(self, url: str, **kwargs) -> dict:
        parsed = urlparse(url)
        match = re.fullmatch(r"/e/([A-Za-z0-9]+)/?", parsed.path)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or not match:
            raise ExtractorError("Byse: invalid embed URL")
        code = match[1]
        origin = f"{parsed.scheme}://{parsed.netloc}"

        details = await self._request_json(f"{origin}/api/videos/{code}/embed/details", url)
        frame_url = details.get("embed_frame_url")
        if isinstance(frame_url, str) and frame_url.strip():
            frame = urlparse(frame_url.strip())
            if frame.scheme != "https" or not frame.hostname or frame.username is not None:
                raise ExtractorError("Byse: invalid player frame URL")
            frame_base = f"{frame.scheme}://{frame.netloc}"
            frame_ref = frame_url.strip()
        else:
            frame_base = origin
            frame_ref = url

        settings = await self._request_json(f"{frame_base}/api/videos/{code}/embed/settings", url, frame_ref)
        captcha_required = bool(settings.get("captcha_required"))

        fingerprint = await self._attest(frame_base, url, frame_ref)

        captcha_token = None
        if captcha_required:
            captcha_token = await self._captcha_token(frame_base, code, url, frame_ref, fingerprint)

        payload = await self._playback(frame_base, code, url, frame_ref, fingerprint, captcha_token)
        data = _decrypt_playback(payload)
        sources = data.get("sources")
        if not isinstance(sources, list) or not sources:
            raise ExtractorError("Byse: player response contains no sources")

        selected = None
        for source in sources:
            if not isinstance(source, dict):
                continue
            mime = source.get("mime_type")
            media_url = source.get("url")
            if not isinstance(media_url, str) or not media_url.startswith("https://"):
                continue
            if mime == "application/vnd.apple.mpegurl" or media_url.endswith(".m3u8"):
                return {
                    "destination_url": media_url,
                    "request_headers": {**self.base_headers, "referer": url},
                    "mediaflow_endpoint": "hls_manifest_proxy",
                }
            if selected is None and (mime == "video/mp4" or media_url.endswith(".mp4")):
                selected = media_url
        if selected:
            return {
                "destination_url": selected,
                "request_headers": {**self.base_headers, "referer": url},
                "mediaflow_endpoint": "proxy_stream_endpoint",
            }
        raise ExtractorError("Byse: no supported stream source in player response")

    async def _request_json(self, api_url: str, embed_url: str, frame_ref: str | None = None) -> dict:
        headers = {
            "referer": frame_ref or embed_url,
            "accept": "application/json",
            "x-embed-parent": embed_url,
        }
        response = await self._make_request(api_url, headers=headers, raise_on_status=False)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ExtractorError("Byse: invalid API response") from exc
        if not isinstance(payload, dict):
            raise ExtractorError("Byse: invalid API response")
        if response.status >= 400:
            raise ExtractorError(
                f"Byse: player API returned {response.status} ({payload.get('error', 'unknown error')})"
            )
        return payload

    async def _attest(self, frame_base: str, embed_url: str, frame_ref: str) -> dict:
        cache_key = (frame_base, embed_url)
        cached = _ATTEST_CACHE.get(cache_key)
        if cached and cached[0] > time.time():
            return cached[1]

        headers = {
            "referer": frame_ref,
            "accept": "application/json",
            "content-type": "application/json",
            "x-embed-parent": embed_url,
        }
        challenge = await self._make_request(
            f"{frame_base}/api/videos/access/challenge", method="POST", headers=headers, raise_on_status=False
        )
        try:
            data = challenge.json()
        except ValueError as exc:
            raise ExtractorError("Byse: invalid attestation challenge") from exc
        nonce = data.get("nonce") if isinstance(data, dict) else None
        challenge_id = data.get("challenge_id") if isinstance(data, dict) else None
        if not isinstance(nonce, str) or not nonce or len(nonce) > 256 or not isinstance(challenge_id, str):
            raise ExtractorError("Byse: invalid attestation challenge")

        private_key = ec.generate_private_key(ec.SECP256R1())
        numbers = private_key.public_key().public_numbers()
        public_key = {
            "kty": "EC",
            "crv": "P-256",
            "x": base64.urlsafe_b64encode(numbers.x.to_bytes(32, "big")).decode().rstrip("="),
            "y": base64.urlsafe_b64encode(numbers.y.to_bytes(32, "big")).decode().rstrip("="),
        }
        der = private_key.sign(nonce.encode(), ec.ECDSA(hashes.SHA256()))
        r, s = utils.decode_dss_signature(der)
        signature = base64.urlsafe_b64encode(r.to_bytes(32, "big") + s.to_bytes(32, "big")).decode().rstrip("=")

        body = {
            "viewer_id": "v" + secrets.token_hex(8),
            "device_id": "d" + secrets.token_hex(8),
            "challenge_id": challenge_id,
            "nonce": nonce,
            "signature": signature,
            "public_key": public_key,
            "client": {
                "user_agent": self.base_headers.get("user-agent", ""),
                "languages": ["en-US", "en"],
                "timezone": "UTC",
                "hardware_concurrency": 4,
                "device_memory": 8,
                "touch_points": 0,
                "platform": "Linux x86_64",
                "screen_width": 1920,
                "screen_height": 1080,
                "color_depth": 24,
                "pixel_ratio": 1,
                "brand_full_versions": [{"brand": "Chromium", "version": "126"}],
            },
            "storage": {},
            "attributes": {"entropy": "medium"},
        }
        attest = await self._make_request(
            f"{frame_base}/api/videos/access/attest",
            method="POST",
            data=json.dumps(body),
            headers=headers,
            raise_on_status=False,
        )
        try:
            result = attest.json()
        except ValueError as exc:
            raise ExtractorError("Byse: invalid attestation response") from exc
        if attest.status >= 400 or not isinstance(result, dict) or not result.get("token"):
            raise ExtractorError("Byse: device attestation failed")
        fingerprint = {
            "token": result["token"],
            "viewer_id": result.get("viewer_id") or "",
            "device_id": result.get("device_id") or "",
            "confidence": result.get("confidence") or 0,
        }
        _ATTEST_CACHE[cache_key] = (time.time() + 240, fingerprint)
        return fingerprint

    async def _captcha_token(
        self, frame_base: str, code: str, embed_url: str, frame_ref: str, fingerprint: dict
    ) -> str:
        cache_key = (frame_base, code)
        cached = _CAPTCHA_CACHE.get(cache_key)
        if cached and cached[0] > time.time():
            return cached[1]

        headers = {
            "referer": frame_ref,
            "accept": "application/json",
            "content-type": "application/json",
            "x-embed-parent": embed_url,
        }
        challenge = await self._make_request(
            f"{frame_base}/api/videos/{code}/embed/captcha",
            method="POST",
            data=json.dumps({"fingerprint": fingerprint}),
            headers=headers,
            raise_on_status=False,
        )
        try:
            data = challenge.json()
        except ValueError as exc:
            raise ExtractorError("Byse: invalid captcha challenge") from exc
        if challenge.status >= 400 or not isinstance(data, dict):
            raise ExtractorError("Byse: captcha challenge failed")
        nonce = data.get("pow_nonce")
        difficulty = data.get("pow_difficulty")
        pow_token = data.get("pow_token")
        if not isinstance(nonce, str) or not nonce or not isinstance(difficulty, int) or not isinstance(pow_token, str):
            raise ExtractorError("Byse: invalid captcha challenge")
        if not 1 <= difficulty <= 20:
            raise ExtractorError("Byse: captcha difficulty out of range")

        solution = await self._solve_pow(nonce, difficulty)

        verify = await self._make_request(
            f"{frame_base}/api/videos/{code}/embed/captcha/verify",
            method="POST",
            data=json.dumps({"pow_token": pow_token, "solution": solution, "fingerprint": fingerprint}),
            headers=headers,
            raise_on_status=False,
        )
        try:
            result = verify.json()
        except ValueError as exc:
            raise ExtractorError("Byse: invalid captcha verification response") from exc
        if (
            verify.status >= 400
            or not isinstance(result, dict)
            or result.get("status") != "ok"
            or not result.get("token")
        ):
            raise ExtractorError("Byse: captcha verification failed")
        token = result["token"]
        _CAPTCHA_CACHE[cache_key] = (time.time() + 1500, token)
        return token

    async def _playback(
        self,
        frame_base: str,
        code: str,
        embed_url: str,
        frame_ref: str,
        fingerprint: dict,
        captcha_token: str | None,
    ) -> dict:
        headers = {
            "referer": frame_ref,
            "accept": "application/json",
            "content-type": "application/json",
            "x-embed-parent": embed_url,
        }
        if captcha_token:
            headers["x-captcha-token"] = captcha_token
        response = await self._make_request(
            f"{frame_base}/api/videos/{code}/embed/playback",
            method="POST",
            data=json.dumps({"fingerprint": fingerprint}),
            headers=headers,
            raise_on_status=False,
        )
        try:
            payload = response.json()
        except ValueError as exc:
            raise ExtractorError("Byse: invalid playback response") from exc
        if response.status == 428 and captcha_token is None:
            # The settings response said no captcha, but the server wants one.
            token = await self._captcha_token(frame_base, code, embed_url, frame_ref, fingerprint)
            return await self._playback(frame_base, code, embed_url, frame_ref, fingerprint, token)
        if response.status >= 400 or not isinstance(payload, dict):
            raise ExtractorError("Byse: playback request failed")
        playback = payload.get("playback")
        if not isinstance(playback, dict):
            raise ExtractorError("Byse: no playback data in player response")
        return playback

    async def _solve_pow(self, nonce: str, difficulty: int) -> str:
        """Solve the captcha proof-of-work, spreading the search over CPU cores.

        Spawns one process per core, each searching a slice of the counter
        space. The first process that finds a solution wins; all workers are
        terminated afterwards so no CPU is wasted once the answer is known.
        """
        workers = max(1, min(8, os.cpu_count() or 1))
        prefix = (nonce + ":").encode()
        # Cover ~99.9% of the expected search space (P(miss) ≈ e^-7).
        limit = 7 * (1 << difficulty) + 1
        budget = min(180.0, max(20.0, (1 << difficulty) / 250.0 / workers * 4))

        ctx = multiprocessing.get_context("spawn")
        result_queue = ctx.Queue()
        stop_event = ctx.Event()
        processes = [
            ctx.Process(
                target=_solve_range_worker,
                args=(prefix, difficulty, worker, workers, limit, result_queue, stop_event),
                daemon=True,
            )
            for worker in range(workers)
        ]
        loop = asyncio.get_running_loop()
        try:
            for process in processes:
                process.start()
        except (OSError, RuntimeError, ValueError):
            # Spawning is not available in this environment (restricted
            # container, frozen interpreter, ...). Fall back to solving in a
            # worker thread; slower, but the event loop stays responsive.
            for process in processes:
                if process.is_alive():
                    process.terminate()
            solution = await loop.run_in_executor(None, _solve_range_thread, prefix, difficulty, limit, budget)
            return str(solution)
        try:
            solution = await loop.run_in_executor(None, result_queue.get, True, budget)
        except queue.Empty as exc:
            raise ExtractorError("Byse: proof-of-work timed out") from exc
        finally:
            stop_event.set()
            for process in processes:
                if process.is_alive():
                    process.join(timeout=1)
                if process.is_alive():
                    process.terminate()
        return str(solution)
