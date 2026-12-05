import re
from urllib.parse import urlsplit

from mediaflow_proxy.extractors.base import BaseExtractor, ExtractorError


class FlyFileExtractor(BaseExtractor):
    async def extract(self, url: str, **kwargs) -> dict:
        parsed = urlsplit(url)
        match = re.fullmatch(r"/v/([A-Za-z0-9]+)(?:/[^?#]*)?", parsed.path)
        if parsed.scheme != "https" or parsed.netloc != "flyfile.app" or not match:
            raise ExtractorError("FlyFile: expected a flyfile.app watch URL")

        headers = {"origin": "https://flyfile.app", "referer": "https://flyfile.app/"}
        response = await self._make_request(
            f"https://api.flyfile.app/api/streaming/assign/{match[1]}",
            headers={**headers, "x-flyfile-host": "flyfile.app"},
            allow_redirects=False,
        )
        try:
            payload = response.json()
            node = urlsplit(payload["url"])
            token = payload["token"]
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ExtractorError("FlyFile: invalid streaming assignment") from exc

        if (
            node.scheme != "https"
            or not re.fullmatch(r"streaming-[a-zA-Z0-9-]+\.flyfile\.app", node.netloc)
            or node.path not in {"", "/"}
            or node.query
            or node.fragment
            or not isinstance(token, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]+", token)
        ):
            raise ExtractorError("FlyFile: invalid streaming node or token")

        return {
            "destination_url": f"https://{node.netloc}/hls/{token}/master.m3u8",
            "request_headers": {**self.base_headers, **headers},
            "mediaflow_endpoint": "hls_manifest_proxy",
        }
