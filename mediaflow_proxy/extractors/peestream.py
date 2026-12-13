import re
from urllib.parse import urlparse

from mediaflow_proxy.extractors.base import BaseExtractor, ExtractorError


class PeestreamExtractor(BaseExtractor):
    async def extract(self, url: str, **kwargs) -> dict:
        parsed = urlparse(url)
        match = re.fullmatch(r"/e/([A-Za-z0-9]+)/?", parsed.path)
        if parsed.scheme != "https" or parsed.netloc != "peeplayer.com" or not match:
            raise ExtractorError("Peestream: invalid embed URL")

        page = await self._make_request(url)
        stok = re.search(r"""var\s+STOK\s*=\s*["']([^"']+)["']""", page.text)
        msg = re.search(r"var\s+MSG_ID\s*=\s*(\d+)", page.text)
        if not stok or not msg or not re.fullmatch(r"[0-9a-fA-F.]+", stok[1]) or len(stok[1]) > 1024:
            raise ExtractorError("Peestream: missing or invalid player session")

        # The server-side native playlist is the no-MSE fallback the browser
        # would use. It carries AES-128 EXT-X-KEY metadata, so standard HLS
        # players can decrypt the segments without the ECDH player bootstrap.
        destination = f"https://peeplayer.com/m/{msg[1]}/native.m3u8?t={stok[1]}"

        return {
            "destination_url": destination,
            "request_headers": {**self.base_headers, "referer": url},
            "mediaflow_endpoint": "hls_manifest_proxy",
        }
