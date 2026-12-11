import base64
import binascii
import json
from typing import Dict, Any
from urllib.parse import urlparse

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from mediaflow_proxy.extractors.base import BaseExtractor, ExtractorError


def _base64url_decode(input_str: str) -> bytes:
    """Decode a base64url-encoded string to bytes."""
    return base64.b64decode(input_str + "=" * (-len(input_str) % 4), altchars=b"-_", validate=True)


def _combine_key_parts(key_parts: list, version: Any) -> bytes:
    if not isinstance(key_parts, list) or not key_parts or len(key_parts) > 30:
        raise ExtractorError("FileMoon: invalid playback key parts")

    if len(key_parts) == 30:
        position = str(version)
        if not (len(position) <= 2 and position.isascii() and position.isdecimal()):
            raise ExtractorError("FileMoon: invalid playback key version")
        index = int(position) - 1
        if not 0 <= index < len(key_parts):
            raise ExtractorError("FileMoon: invalid playback key version")
        key_parts = [key_parts[index], key_parts[-index - 1]]
        valid_lengths = (32,)
    else:
        valid_lengths = (16, 24, 32)

    if any(not isinstance(part, str) or not part or len(part) > 44 for part in key_parts):
        raise ExtractorError("FileMoon: invalid playback key parts")
    key = b"".join(_base64url_decode(part) for part in key_parts)
    if len(key) not in valid_lengths:
        raise ExtractorError("FileMoon: invalid playback key length")
    return key


def _decrypt_playback(playback: dict) -> dict:
    """Decode and authenticate the FileMoon player response."""
    try:
        key = _combine_key_parts(playback["key_parts"], playback.get("version"))
        iv = _base64url_decode(playback["iv"])
        payload = _base64url_decode(playback["payload"])
        plaintext = AESGCM(key).decrypt(iv, payload, None)
        data = json.loads(plaintext)
    except (binascii.Error, ValueError, TypeError, KeyError, InvalidTag) as error:
        raise ExtractorError("FileMoon: invalid encrypted playback data") from error
    if not isinstance(data, dict):
        raise ExtractorError("FileMoon: invalid playback response")
    return data


class FileMoonExtractor(BaseExtractor):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.mediaflow_endpoint = "hls_manifest_proxy"

    async def extract(self, url: str, **kwargs) -> Dict[str, Any]:
        # URL format: https://filemoon.sx/e/{code} or https://filemoon.sx/d/{code}
        parsed = urlparse(url)
        path = parsed.path.rstrip("/")
        code = path.split("/")[-1] if path else None

        if not code or code in ("e", "d"):
            raise ExtractorError(f"Could not extract video code from URL: {url}")

        api_url = f"{parsed.scheme}://{parsed.netloc}/api/videos/{code}"

        headers = {"Referer": url}
        response = await self._make_request(api_url, headers=headers)

        try:
            data = response.json()
        except Exception as e:
            raise ExtractorError(f"Failed to parse API response: {e}")

        if "error" in data:
            raise ExtractorError(f"FileMoon API error: {data['error']}")

        playback = data.get("playback")
        if not isinstance(playback, dict) or not playback.get("key_parts") or not playback.get("payload"):
            raise ExtractorError("No playback data available")

        decrypted = _decrypt_playback(playback)

        sources = decrypted.get("sources", [])
        hls_source = None
        for source in sources:
            if source.get("mime_type") == "application/vnd.apple.mpegurl":
                hls_source = source
                break

        if not hls_source:
            raise ExtractorError("No HLS source found in decrypted playback")

        destination_url = hls_source["url"]

        self.base_headers["referer"] = url

        return {
            "destination_url": destination_url,
            "request_headers": self.base_headers,
            "mediaflow_endpoint": self.mediaflow_endpoint,
        }
