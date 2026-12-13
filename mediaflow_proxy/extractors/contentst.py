import hashlib
import json
import re
from urllib.parse import urlparse

from bs4 import BeautifulSoup, SoupStrainer

from mediaflow_proxy.extractors.base import BaseExtractor, ExtractorError


class ContentStExtractor(BaseExtractor):
    async def extract(self, url: str, **kwargs) -> dict:
        parsed = urlparse(url)
        match = re.fullmatch(r"/(?:e|v)/([A-Za-z0-9]+)/?", parsed.path)
        if parsed.scheme != "https" or parsed.netloc != "content.st" or not match:
            raise ExtractorError("ContentSt: invalid embed or watch URL")

        code = match[1]
        page = await self._make_request(url)
        config_node = BeautifulSoup(page.text, "lxml", parse_only=SoupStrainer(id="pcfg")).find(id="pcfg")
        if not config_node or not config_node.string:
            raise ExtractorError("ContentSt: player configuration missing")
        try:
            config = json.loads(config_node.string)
        except ValueError as exc:
            raise ExtractorError("ContentSt: invalid player configuration") from exc
        if not isinstance(config, dict):
            raise ExtractorError("ContentSt: invalid player configuration")

        src = config.get("src")
        if config.get("needCheck") or not isinstance(src, str) or not src.startswith("https://"):
            # The stream address is only handed out after a clean ad-block check.
            # Replicate the browser's report: no blocker detected and the SHA-256
            # proof of the served ad plan, exactly as player-page.js computes it.
            plan = config.get("plan")
            plan_json = json.dumps(plan, separators=(",", ":")) if plan is not None else "undefined"
            proof = hashlib.sha256(plan_json.encode()).hexdigest()
            response = await self._make_request(
                f"https://content.st/x/k/{code}",
                method="POST",
                data=json.dumps({"bc": "", "pd": proof, "pk": config.get("pk") or "", "pe": config.get("pe") or 0}),
                headers={
                    "referer": url,
                    "origin": "https://content.st",
                    "content-type": "application/json",
                },
                raise_on_status=False,
            )
            try:
                payload = response.json()
            except ValueError as exc:
                raise ExtractorError("ContentSt: invalid player check response") from exc
            if not isinstance(payload, dict) or not payload.get("ok"):
                raise ExtractorError("ContentSt: the player check did not pass")
            src = payload.get("src")

        if not isinstance(src, str) or not src.startswith("https://") or len(src) > 4096:
            raise ExtractorError("ContentSt: no valid stream source in player configuration")
        is_hls = config.get("typ") == "application/x-mpegURL" or src.endswith(".m3u8")

        return {
            "destination_url": src,
            "request_headers": {**self.base_headers, "referer": url},
            "mediaflow_endpoint": "hls_manifest_proxy" if is_hls else "proxy_stream_endpoint",
        }
