import asyncio
import re
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

from mediaflow_proxy.extractors.base import BaseExtractor, ExtractorError
from mediaflow_proxy.extractors.public_player import PublicPlayer, player_urljoin, public_https_host
from mediaflow_proxy.extractors.vidmoly import VidmolyExtractor
from mediaflow_proxy.extractors.vidoza import VidozaExtractor
from mediaflow_proxy.extractors.voe import VoeExtractor


SX_ORIGIN = "https://serienstream.to"
SX_EPISODE = re.compile(r"/serie/(?:stream/)?[\w-]+/staffel-\d+/episode-\d+/?", re.ASCII)
SX_BLOCKED_PROVIDERS = frozenset({"doodstream", "streamtape"})
SX_BLOCKED_DOMAINS = frozenset(
    {"doodstream.com", "dood.to", "dsvplay.com", "myvidplay.com", "playmogo.com", "streamtape.com", "streamta.pe"}
)
SX_PROVIDERS = {
    "voe": (VoeExtractor, "hls_manifest_proxy"),
    "vidoza": (VidozaExtractor, "proxy_stream_endpoint"),
    "vidmoly": (VidmolyExtractor, "hls_manifest_proxy"),
}
SX_FORMATS = {"m3u8": "hls_manifest_proxy", "m3u": "hls_manifest_proxy", "mp4": "proxy_stream_endpoint"}


def is_sx_episode(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return (
        parts.scheme == "https" and parts.netloc.lower() == "serienstream.to" and bool(SX_EPISODE.fullmatch(parts.path))
    )


def _provider_name(value: str) -> str:
    name = value.strip().casefold()
    return "doodstream" if name in {"playmogo", "doodestream"} else name


def _language(row) -> str:
    return (row.get("data-language-id") or row.get("data-language-label") or "").strip().casefold()


def _german_language(row) -> str:
    label = re.sub(r"[\s_-]+", " ", row.get("data-language-label", "").strip().casefold())
    if label in {"de", "de de", "deutsch", "german", "ger dub"}:
        return "de"
    if label in {
        "de sub",
        "ger sub",
        "deutsch sub",
        "deutsch (untertitel)",
        "deutsche untertitel",
        "german subtitles",
        "german sub",
        "japanisch mit deutschen untertiteln",
        "englisch mit deutschen untertiteln",
    }:
        return "de-sub"
    return ""


class SxExtractor(BaseExtractor):
    async def extract(
        self,
        url: str,
        *,
        provider: str | None = None,
        providers: list[str] | None = None,
        language: str | None = None,
        extension: str | None = None,
        **kwargs,
    ) -> dict:
        if not is_sx_episode(url):
            raise ExtractorError("SerienStream: expected a serienstream.to episode URL")
        wanted = _provider_name(provider) if isinstance(provider, str) else None
        if wanted in SX_BLOCKED_PROVIDERS:
            raise ExtractorError(f"SerienStream: provider {wanted} is blocked for sx")
        if provider is not None and wanted not in SX_PROVIDERS:
            raise ExtractorError("SerienStream: unsupported provider")
        allowed = None
        if providers is not None:
            if provider is not None or not isinstance(providers, list) or not 1 <= len(providers) <= len(SX_PROVIDERS):
                raise ExtractorError("SerienStream: provide one ordered list of supported hosters")
            allowed = [_provider_name(name) for name in providers if isinstance(name, str)]
            if len(set(allowed)) != len(providers) or any(name not in SX_PROVIDERS for name in allowed):
                raise ExtractorError("SerienStream: providers contains blocked, duplicate or unsupported hosters")
        if language is not None and language not in ("de-preferred", "de", "de-sub"):
            raise ExtractorError("SerienStream: unsupported language selection")
        if extension is not None and extension not in SX_FORMATS:
            raise ExtractorError("SerienStream: use the generic endpoint, .m3u8 or .mp4")

        try:
            return await asyncio.wait_for(self._extract_episode(url, wanted, allowed, language, extension), timeout=25)
        except asyncio.TimeoutError as exc:
            raise ExtractorError("SerienStream: episode extraction timed out") from exc

    async def _extract_episode(
        self, url: str, wanted: str | None, allowed: list[str] | None, language: str | None, extension: str | None
    ) -> dict:
        headers = {"user-agent": self.base_headers["user-agent"]}
        endpoint = SX_FORMATS.get(extension)
        async with (
            PublicPlayer(keep_cookies=True) as episode,
            PublicPlayer(blocked_domains=SX_BLOCKED_DOMAINS) as player,
        ):
            response = await episode.request(url, headers=headers, allow_redirects=False)
            if response.status != 200:
                raise ExtractorError("SerienStream: episode redirected outside the supported route")
            page = BeautifulSoup(response.text, "lxml")
            rows = []
            for row in page.select(".link-box[data-provider-name]"):
                name = _provider_name(row["data-provider-name"])
                if name in SX_BLOCKED_PROVIDERS:
                    continue
                if name in SX_PROVIDERS and (wanted is None or name == wanted) and (allowed is None or name in allowed):
                    rows.append((name, row))

            if allowed is None:
                # Sort is stable so other hosters retain the order of the episode page.
                rows.sort(key=lambda candidate: candidate[0] != "voe")
            else:
                rows.sort(key=lambda candidate: allowed.index(candidate[0]))
            if not rows:
                if self._challenge(page):
                    raise ExtractorError("SerienStream: the episode requires an interactive challenge")
                raise ExtractorError(
                    f"SerienStream: {'requested provider ' + wanted if wanted else 'supported hoster'} missing"
                )
            # Default to German-preferred when no language is specified
            effective_language = language if language is not None else "de-preferred"
            if effective_language == "de-preferred":
                selected_language = "de" if any(_german_language(row) == "de" for _, row in rows) else "de-sub"
                # Filter to German language rows; if none match, fall back to all rows (no language info available)
                german_rows = [(name, row) for name, row in rows if _german_language(row) == selected_language]
                rows = german_rows if german_rows else rows
            else:
                selected_language = effective_language
                rows = [(name, row) for name, row in rows if _german_language(row) == selected_language]
                if not rows:
                    raise ExtractorError("SerienStream: no eligible hoster has the requested language")
            candidates = [(name, row) for name, row in rows if not endpoint or SX_PROVIDERS[name][1] == endpoint]
            if not candidates:
                raise ExtractorError("SerienStream: no hoster offers the requested format for this selection")

            errors = []
            for name, row in candidates:
                try:
                    embed = await self._embed(episode, url, headers, page, row)
                    extractor = SX_PROVIDERS[name][0]({**headers, "referer": url})
                    extractor.public_player = player
                    result = await extractor.extract(embed)
                    if endpoint and result["mediaflow_endpoint"] != endpoint:
                        raise ExtractorError("Player returned a different format")
                    await player.check_destination(result["destination_url"])
                    # Always include sx_language in the result for token signing
                    result["sx_language"] = selected_language
                    return result
                except ExtractorError as exc:
                    errors.append(f"{name}: {exc}")
            raise ExtractorError("SerienStream: " + "; ".join(dict.fromkeys(errors)))

    @staticmethod
    def _challenge(page: BeautifulSoup) -> bool:
        return bool(
            page.select_one(".cf-turnstile, [name='cf-turnstile-response'], #challenge-form, #cf-challenge-running")
        )

    async def _embed(self, episode: PublicPlayer, episode_url: str, headers: dict, page: BeautifulSoup, row) -> str:
        auto_embed = row.get("data-auto-embed", "")
        if auto_embed.startswith(("https://", "//")):
            return self._external_embed(episode_url, auto_embed)

        if self._challenge(page):
            raise ExtractorError("SerienStream: the player requires an interactive challenge")
        try:
            play_url = urlsplit(row.get("data-play-url", ""))
        except ValueError as exc:
            raise ExtractorError("SerienStream: invalid player link") from exc
        tokens = parse_qs(play_url.query).get("t", [])
        csrf = page.select_one('meta[name="csrf-token"][content]')
        if (
            play_url.scheme
            or play_url.netloc
            or play_url.path != "/r"
            or len(tokens) != 1
            or not csrf
            or not csrf["content"]
        ):
            raise ExtractorError("SerienStream: missing player link or session token")

        response = await episode.request(
            f"{SX_ORIGIN}/r",
            method="POST",
            headers={**headers, "origin": SX_ORIGIN, "referer": episode_url},
            data={"t": tokens[0], "_token": csrf["content"]},
            allow_redirects=False,
        )
        if response.status in {301, 302, 303, 307, 308}:
            location = next((value for key, value in response.headers.items() if key.lower() == "location"), "")
            return self._external_embed(response.url, location)
        player_page = BeautifulSoup(response.text, "lxml")
        if self._challenge(player_page):
            raise ExtractorError("SerienStream: the player requires an interactive challenge")
        iframe = player_page.select_one("iframe[src]")
        if iframe:
            return self._external_embed(response.url, iframe["src"])
        raise ExtractorError("SerienStream: player response contained no embed")

    @staticmethod
    def _external_embed(origin_url: str, value: str) -> str:
        embed = player_urljoin(origin_url, value)
        if public_https_host(embed) == "serienstream.to":
            raise ExtractorError("SerienStream: player response did not contain an external embed")
        return embed
