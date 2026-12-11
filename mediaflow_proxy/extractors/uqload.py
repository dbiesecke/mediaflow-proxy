import re
from typing import Dict, Any
from urllib.parse import urljoin, urlparse

from curl_cffi.requests import AsyncSession

from mediaflow_proxy.extractors.base import BaseExtractor, ExtractorError
from mediaflow_proxy.utils.packed import UnpackingError, detect, unpack


class UqloadExtractor(BaseExtractor):
    """Uqload URL extractor.

    Uses curl_cffi + Chrome impersonation to handle Cloudflare protection.
    Follows redirects automatically (uqload.bz/co/io all redirect to uqload.is).
    The player config may be served as plain JSON or packed with Dean Edwards' p.a.c.k.e.r.
    """

    _SOURCES_OBJECT = re.compile(r"""sources\s*:\s*\[\s*\{\s*file\s*:\s*["']([^"']+)""")
    _SOURCES_BARE = re.compile(r"""sources\s*:\s*\[["'](https?://[^"']+)""")

    @classmethod
    def _find_video(cls, text: str) -> str | None:
        match = cls._SOURCES_OBJECT.search(text) or cls._SOURCES_BARE.search(text)
        return match.group(1) if match else None

    async def extract(self, url: str, **kwargs) -> Dict[str, Any]:
        proxy = self._get_proxy(url)
        async with AsyncSession() as session:
            response = await session.get(
                url,
                impersonate="chrome",
                timeout=30,
                allow_redirects=True,
                **({"proxy": proxy} if proxy else {}),
            )

        if response.status_code >= 400:
            raise ExtractorError(f"HTTP {response.status_code} while fetching {url}")

        video_url = self._find_video(response.text)
        # Pages packed with Dean Edwards' p.a.c.k.e.r hide the real sources array.
        if video_url is None and detect(response.text):
            try:
                video_url = self._find_video(unpack(response.text))
            except (UnpackingError, ValueError, KeyError):
                video_url = None
        if video_url is None:
            raise ExtractorError("Uqload: video URL not found in page source")

        final_url = str(response.url)
        if not video_url.startswith(("http://", "https://")):
            video_url = urljoin(final_url, video_url)
        self.base_headers["referer"] = urljoin(final_url, "/")
        extension = urlparse(video_url).path.lower().rsplit(".", 1)[-1]
        endpoint = "hls_manifest_proxy" if extension == "m3u8" else self.mediaflow_endpoint
        return {
            "destination_url": video_url,
            "request_headers": self.base_headers,
            "mediaflow_endpoint": endpoint,
        }
