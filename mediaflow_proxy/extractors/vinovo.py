import re
from urllib.parse import unquote, urlsplit

from bs4 import BeautifulSoup

from mediaflow_proxy.extractors.base import BaseExtractor, ExtractorError


class VinovoExtractor(BaseExtractor):
    async def extract(self, url: str, **kwargs) -> dict:
        parsed = urlsplit(url)
        match = re.fullmatch(r"/[de]/([A-Za-z0-9]+)/?", parsed.path)
        if parsed.scheme != "https" or parsed.netloc != "vinovo.to" or not match:
            raise ExtractorError("Vinovo: expected a vinovo.to watch or embed URL")

        file_code = match[1]
        origin = "https://vinovo.to"
        embed_url = f"{origin}/e/{file_code}"
        page = await self._make_request(embed_url, allow_redirects=False)
        soup = BeautifulSoup(page.text, "lxml")
        video = soup.find("video", id="video")
        meta = soup.find("meta", attrs={"name": "token"})
        cdn = video.get("data-base", "") if video else ""
        page_token = meta.get("content") if meta else None
        if not page_token or not re.fullmatch(r"https://(?:[a-z0-9-]+\.)+vincdn\.net/?", cdn):
            raise ExtractorError("Vinovo: missing or invalid player configuration")
        set_cookie = next((value for name, value in page.headers.items() if name.lower() == "set-cookie"), "")
        session_cookie = re.match(r"PHPSESSID=[A-Za-z0-9,-]+(?=;|$)", set_cookie)
        if not session_cookie:
            raise ExtractorError("Vinovo: missing player session cookie")

        # The public embed requests its stream token in the same session on page load.
        response = await self._make_request(
            f"{origin}/api/file/url/{file_code}",
            method="POST",
            data={"recaptcha": "", "token": page_token},
            headers={
                "referer": embed_url,
                "origin": origin,
                "x-requested-with": "XMLHttpRequest",
                "cookie": session_cookie[0],
            },
            allow_redirects=False,
        )
        try:
            payload = response.json()
        except ValueError as exc:
            raise ExtractorError("Vinovo: invalid player API response") from exc
        token = payload.get("token") if isinstance(payload, dict) else None
        stream_path = unquote(token) if isinstance(token, str) else ""
        if not re.fullmatch(r"[A-Za-z0-9_+=-]+(?:/[A-Za-z0-9_+=-]+)*", stream_path):
            raise ExtractorError("Vinovo: no valid MP4 stream token returned")

        return {
            "destination_url": f"{cdn.rstrip('/')}/stream/{stream_path}",
            "request_headers": self.base_headers.copy(),
            "mediaflow_endpoint": self.mediaflow_endpoint,
        }
