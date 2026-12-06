import asyncio
from urllib.parse import parse_qs, urlsplit

from mediaflow_proxy.extractors.base import ExtractorError
from mediaflow_proxy.extractors.public_player import PublicPlayer, player_urljoin

PROBE_HEADERS = {"skip_auto_headers": {"User-Agent"}}


async def _hls_sample(player: PublicPlayer, url: str) -> bool:
    for depth in range(2):
        response = await player.request(url, **PROBE_HEADERS)
        lines = [line.strip() for line in response.text.splitlines() if line.strip()]
        if response.status != 200 or not lines or lines[0] != "#EXTM3U":
            return False
        # These playlists depend on more objects or request semantics than a segment alone.
        if any(
            line.startswith(("#EXT-X-KEY:", "#EXT-X-SESSION-KEY:", "#EXT-X-MAP:", "#EXT-X-MEDIA:", "#EXT-X-BYTERANGE:"))
            for line in lines
        ):
            return False
        variants = [lines[i + 1] for i, line in enumerate(lines[:-1]) if line.startswith("#EXT-X-STREAM-INF:")]
        if variants:
            if depth or len(variants) != 1 or variants[0].startswith("#"):
                return False
            url = player_urljoin(response.url, variants[0])
            continue
        segment = next(
            (
                lines[i + 1]
                for i, line in enumerate(lines[:-1])
                if line.startswith("#EXTINF:") and not lines[i + 1].startswith("#")
            ),
            None,
        )
        if segment is None:
            return False
        media = await player.request(
            player_urljoin(response.url, segment),
            headers={"Range": "bytes=0-511"},
            prefix_bytes=512,
            **PROBE_HEADERS,
        )
        return media.status in {200, 206} and (
            media.content[0] == media.content[188] == media.content[376] == 0x47
            or media.content[4:8] in {b"ftyp", b"styp", b"moof"}
        )
    return False


async def can_redirect_direct(url: str, endpoint: str) -> bool:
    """Check media with a fresh session and no provider headers."""
    if endpoint not in {"proxy_stream_endpoint", "hls_manifest_proxy"}:
        return False
    try:
        async with asyncio.timeout(4), PublicPlayer() as player:
            if endpoint == "hls_manifest_proxy":
                return await _hls_sample(player, url)
            response = await player.request(url, headers={"Range": "bytes=0-31"}, prefix_bytes=32, **PROBE_HEADERS)
            content_range = next((v for k, v in response.headers.items() if k.lower() == "content-range"), "")
            return response.status == 206 and content_range.startswith("bytes 0-") and response.content[4:8] == b"ftyp"
    except (ExtractorError, TimeoutError, ValueError):
        return False


def safe_direct_destination(url: str) -> bool:
    """Keep local authentication parameters out of a public Location."""
    try:
        return "api_password" not in {key.casefold() for key in parse_qs(urlsplit(url).query)}
    except ValueError:
        return False
