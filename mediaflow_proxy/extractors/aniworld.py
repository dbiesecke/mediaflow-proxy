import asyncio
import re
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

from mediaflow_proxy.extractors.base import BaseExtractor, ExtractorError
from mediaflow_proxy.extractors.filemoon import FileMoonExtractor
from mediaflow_proxy.extractors.public_player import PublicPlayer, player_urljoin, public_https_host
from mediaflow_proxy.extractors.sx import SX_BLOCKED_DOMAINS, SX_FORMATS, SX_PROVIDERS, SxExtractor

EPISODE = re.compile(r"/anime/(?:stream/)?[\w-]+/staffel-[1-9]\d*/episode-[1-9]\d*/?", re.ASCII)
REDIRECT = re.compile(r"/redirect/\d+/?", re.ASCII)
PROVIDERS = {**SX_PROVIDERS, "filemoon": (FileMoonExtractor, "hls_manifest_proxy")}
LANGUAGES = {"1": 0, "3": 1}


class AniWorldExtractor(BaseExtractor):
    async def extract(self, url: str, *, provider: str | None = None, extension: str | None = None, **kwargs) -> dict:
        host = public_https_host(url)
        parts = urlsplit(url)
        if host != "aniworld.to" or not EPISODE.fullmatch(parts.path):
            raise ExtractorError("AniWorld: expected an aniworld.to episode URL")
        # AniWorld's legacy route may send an HTTP Location for the same episode.
        url = parts._replace(path=parts.path.replace("/anime/stream/", "/anime/", 1), fragment="").geturl()
        wanted = provider.strip().casefold() if isinstance(provider, str) else None
        if provider is not None and wanted not in PROVIDERS:
            raise ExtractorError("AniWorld: unsupported provider")
        if extension is not None and extension not in SX_FORMATS:
            raise ExtractorError("AniWorld: use the generic endpoint, .m3u8 or .mp4")
        try:
            async with asyncio.timeout(25):
                return await self._extract_episode(url, wanted, SX_FORMATS.get(extension))
        except TimeoutError as exc:
            raise ExtractorError("AniWorld: episode extraction timed out") from exc

    async def _extract_episode(self, url: str, provider: str | None, endpoint: str | None) -> dict:
        headers = {"user-agent": self.base_headers["user-agent"]}
        async with (
            PublicPlayer(keep_cookies=True) as episode,
            PublicPlayer(blocked_domains=SX_BLOCKED_DOMAINS) as player,
        ):
            for _ in range(3):
                response = await episode.request(url, headers=headers, allow_redirects=False)
                if response.status == 200:
                    break
                location = next((v for k, v in response.headers.items() if k.lower() == "location"), "")
                target = player_urljoin(url, location)
                if (
                    response.status not in {301, 302, 303, 307, 308}
                    or not location
                    or public_https_host(target) != "aniworld.to"
                    or not EPISODE.fullmatch(urlsplit(target).path)
                    or urlsplit(target).path.replace("/anime/stream/", "/anime/", 1).rstrip("/")
                    != urlsplit(url).path.replace("/anime/stream/", "/anime/", 1).rstrip("/")
                ):
                    raise ExtractorError("AniWorld: episode redirected outside its supported route")
                url = target
            else:
                raise ExtractorError("AniWorld: too many episode redirects")

            page = BeautifulSoup(response.text, "lxml")
            candidates = []
            for row in page.select("[data-provider-name][data-play-url], li[data-link-id][data-lang-key]"):
                label = row.select_one("h4")
                name = (
                    (row.get("data-provider-name") or (label.get_text(strip=True) if label else "")).strip().casefold()
                )
                language = row.get("data-language-id") or row.get("data-lang-key")
                if language not in LANGUAGES or name not in PROVIDERS or (provider and name != provider):
                    continue
                extractor, expected_endpoint = PROVIDERS[name]
                if endpoint and endpoint != expected_endpoint:
                    continue
                anchor = row.select_one("a.watchEpisode[href]")
                link_id = row.get("data-link-id")
                link = (
                    row.get("data-play-url")
                    or row.get("data-link-target")
                    or (anchor["href"] if anchor else None)
                    or (f"/redirect/{link_id}" if link_id else None)
                )
                if link:
                    candidates.append((LANGUAGES[language], name, extractor, link))

            if SxExtractor._challenge(page):
                raise ExtractorError("AniWorld: the episode requires an interactive challenge")
            if not candidates:
                raise ExtractorError("AniWorld: no supported hoster for the requested format in German Dub or Sub")

            playback_headers = {**headers, "referer": url}
            failed = set()
            for _, name, extractor, link in sorted(candidates, key=lambda candidate: candidate[0]):
                try:
                    embed = await self._embed(episode, url, link, playback_headers)
                    hoster = extractor(playback_headers)
                    hoster.public_player = player
                    result = await hoster.extract(embed)
                    if endpoint and result["mediaflow_endpoint"] != endpoint:
                        raise ExtractorError("Player returned a different format")
                    await player.check_destination(result["destination_url"])
                    return result
                except (ExtractorError, ValueError):
                    failed.add(name)
            raise ExtractorError(f"AniWorld: no playable source resolved ({', '.join(sorted(failed))})")

    @staticmethod
    async def _embed(episode: PublicPlayer, url: str, link: str, headers: dict) -> str:
        target = player_urljoin(url, link)
        if public_https_host(target) != "aniworld.to":
            raise ExtractorError("AniWorld: expected a same-site hoster route")
        for _ in range(5):
            parts = urlsplit(target)
            if not REDIRECT.fullmatch(parts.path) and not (parts.path == "/r" and parse_qs(parts.query).get("t")):
                raise ExtractorError("AniWorld: invalid hoster route")
            response = await episode.request(target, headers=headers, allow_redirects=False)
            location = next((value for key, value in response.headers.items() if key.lower() == "location"), None)
            if response.status not in {301, 302, 303, 307, 308} or not location:
                raise ExtractorError("AniWorld: hoster route did not redirect")
            target = player_urljoin(target, location)
            if public_https_host(target) != "aniworld.to":
                return target
        raise ExtractorError("AniWorld: hoster redirect did not resolve")
