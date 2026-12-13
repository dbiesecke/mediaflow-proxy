import base64
import json
import re
from urllib.parse import urlparse

from mediaflow_proxy.extractors.base import BaseExtractor, ExtractorError


class StreamCashExtractor(BaseExtractor):
    async def extract(self, url: str, **kwargs) -> dict:
        parsed = urlparse(url)
        match = re.fullmatch(r"/embed/([A-Za-z0-9]+)/?", parsed.path)
        if parsed.scheme != "https" or parsed.netloc != "streamcash.to" or not match:
            raise ExtractorError("StreamCash: invalid embed URL")

        page = await self._make_request(url)
        config = re.search(r"__PCr\s*=\s*['\"]([A-Za-z0-9+/=]+)['\"]", page.text)
        if not config:
            raise ExtractorError("StreamCash: player configuration missing")
        try:
            data = json.loads(base64.b64decode(config[1] + "=" * (-len(config[1]) % 4)))
        except (ValueError, TypeError) as exc:
            raise ExtractorError("StreamCash: invalid player configuration") from exc

        src = data.get("src") if isinstance(data, dict) else None
        if not isinstance(src, str) or not src.startswith("https://") or len(src) > 4096:
            raise ExtractorError("StreamCash: no valid stream source in player configuration")
        is_hls = data.get("typ") == "application/x-mpegURL" or src.endswith(".m3u8")

        return {
            "destination_url": src,
            "request_headers": {**self.base_headers, "referer": url},
            "mediaflow_endpoint": "hls_manifest_proxy" if is_hls else "proxy_stream_endpoint",
        }
