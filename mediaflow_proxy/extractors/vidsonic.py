import re
from urllib.parse import urlsplit

from mediaflow_proxy.extractors.base import BaseExtractor, ExtractorError


class VidsonicExtractor(BaseExtractor):
    async def extract(self, url: str, **kwargs) -> dict:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.netloc != "vidsonic.net"
            or not re.fullmatch(r"/e/[A-Za-z0-9]+/?", parsed.path)
        ):
            raise ExtractorError("Vidsonic: expected a vidsonic.net embed URL")

        page = await self._make_request(url, allow_redirects=False)
        player = re.search(r"""\bconst\s+_0x1\s*=\s*['"]([0-9a-fA-F|]+)['"]\s*;""", page.text)
        if not player:
            raise ExtractorError("Vidsonic: player source missing")
        try:
            destination = bytes.fromhex(player[1].replace("|", "")).decode("ascii")[::-1]
            media = urlsplit(destination)
        except ValueError as exc:
            raise ExtractorError("Vidsonic: invalid player source") from exc

        if media.scheme != "https" or not media.hostname or media.username is not None:
            raise ExtractorError("Vidsonic: invalid media URL")
        extension = media.path.lower().rsplit(".", 1)[-1]
        if extension not in {"mp4", "m3u8"}:
            raise ExtractorError("Vidsonic: unsupported media format")

        return {
            "destination_url": destination,
            "request_headers": {**self.base_headers, "referer": url, "origin": "https://vidsonic.net"},
            "mediaflow_endpoint": "hls_manifest_proxy" if extension == "m3u8" else self.mediaflow_endpoint,
        }
