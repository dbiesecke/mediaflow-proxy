import html
import json
import re
from urllib.parse import urlparse

from bs4 import BeautifulSoup, SoupStrainer

from mediaflow_proxy.extractors.base import BaseExtractor, ExtractorError

STREAMORIGIN_HOSTS = frozenset({"embedorigin.cc", "streamorigin.cc"})


class StreamOriginExtractor(BaseExtractor):
    async def extract(self, url: str, **kwargs) -> dict:
        parsed = urlparse(url)
        match = re.fullmatch(r"/e/([A-Za-z0-9]+)/?", parsed.path)
        if parsed.scheme != "https" or parsed.netloc not in STREAMORIGIN_HOSTS or not match:
            raise ExtractorError("StreamOrigin: invalid embed URL")

        code = match[1]
        origin = f"{parsed.scheme}://{parsed.netloc}"

        # The ad-gate reload is occasionally flaky (challenge or rate limit),
        # so retry the whole flow once with a fresh page and a fresh token.
        last_error: ExtractorError | None = None
        for _ in range(2):
            try:
                return await self._extract_once(origin, code, url)
            except ExtractorError as exc:
                last_error = exc
        assert last_error is not None
        raise last_error

    async def _extract_once(self, origin: str, code: str, url: str) -> dict:
        page = await self._make_request(url)
        data = self._player_config(page.text)
        if not data:
            raise ExtractorError("StreamOrigin: player configuration missing")

        hls = data.get("hls")
        mp4 = data.get("mp4")
        ad = data.get("ad")

        if not isinstance(hls, str) or not hls.startswith("https://"):
            # The first page load holds no stream address. The signed ad-gate
            # token from the initial config unlocks it on a second load.
            if not isinstance(ad, str) or not ad or len(ad) > 4096:
                raise ExtractorError("StreamOrigin: no stream source and no ad token in player configuration")
            response = await self._make_request(
                f"{origin}/e/{code}?ad={ad}",
                headers={"referer": url},
                raise_on_status=False,
            )
            data = self._player_config(response.text)
            if not data:
                raise ExtractorError("StreamOrigin: player configuration missing after ad gate")
            hls = data.get("hls")
            mp4 = data.get("mp4")

        if isinstance(hls, str) and hls.startswith("https://") and len(hls) <= 4096:
            return {
                "destination_url": hls,
                "request_headers": {**self.base_headers, "referer": url},
                "mediaflow_endpoint": "hls_manifest_proxy",
            }
        if isinstance(mp4, str) and mp4.startswith("https://") and len(mp4) <= 4096:
            return {
                "destination_url": mp4,
                "request_headers": {**self.base_headers, "referer": url},
                "mediaflow_endpoint": "proxy_stream_endpoint",
            }
        raise ExtractorError("StreamOrigin: no valid stream source in player configuration")

    @staticmethod
    def _player_config(page_text: str) -> dict | None:
        node = BeautifulSoup(page_text, "lxml", parse_only=SoupStrainer(id="so-play")).find(id="so-play")
        if not node or not node.string:
            return None
        try:
            payload = json.loads(html.unescape(node.string))
        except ValueError:
            return None
        data = payload.get("data") if isinstance(payload, dict) else None
        return data if isinstance(data, dict) else None
