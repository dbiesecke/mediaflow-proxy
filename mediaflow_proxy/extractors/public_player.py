import asyncio
from ipaddress import ip_address
from urllib.parse import urljoin, urlsplit

import aiohttp
from aiohttp.resolver import ThreadedResolver

from mediaflow_proxy.extractors.base import ExtractorError, HttpResponse


def player_urljoin(base: str, target: str) -> str:
    try:
        return urljoin(base, target)
    except ValueError as exc:
        raise ExtractorError("Invalid URL in player response") from exc


def public_https_host(url: str) -> str:
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        if parsed.scheme != "https" or not host or parsed.username is not None or parsed.port not in (443, None):
            raise ValueError
    except ValueError as exc:
        raise ExtractorError("Player URL must use public HTTPS") from exc

    try:
        address = ip_address(host)
    except ValueError:
        return host
    if not address.is_global or address.is_multicast:
        raise ExtractorError("Player URL resolves to a non-public address")
    return host


class PublicPlayerResolver(ThreadedResolver):
    async def resolve(self, host, port=0, family=0):
        addresses = await super().resolve(host, port, family)
        for address in addresses:
            ip = ip_address(address["host"].split("%", 1)[0])
            if not ip.is_global or ip.is_multicast:
                raise ExtractorError("Player URL resolves to a non-public address")
        return addresses


class PublicPlayer:
    """Fetch provider pages using only public HTTPS addresses selected by the connector."""

    def __init__(self, *, keep_cookies: bool = False, blocked_domains: frozenset[str] = frozenset()):
        self.blocked_domains = blocked_domains
        self.resolver = PublicPlayerResolver()
        self.session = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(resolver=self.resolver),
            cookie_jar=aiohttp.CookieJar() if keep_cookies else aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=7),
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        await self.session.close()
        await self.resolver.close()

    async def check_destination(self, url: str) -> None:
        host = self._host(url)
        try:
            await self.resolver.resolve(host, 443)
        except OSError as exc:
            raise ExtractorError(f"Player host {host} could not be resolved") from exc

    def _host(self, url: str) -> str:
        host = public_https_host(url).rstrip(".")
        if any(host == domain or host.endswith(f".{domain}") for domain in self.blocked_domains):
            raise ExtractorError(f"Player host {host} is blocked for sx")
        return host

    async def request(
        self, url, method="GET", headers=None, *, allow_redirects=True, prefix_bytes: int | None = None, **kwargs
    ) -> HttpResponse:
        headers = {
            key.lower(): value for key, value in (headers or {}).items() if key.lower() not in {"cookie", "host"}
        }
        for _ in range(5):
            host = self._host(url)
            try:
                async with self.session.request(
                    method, url, headers=headers, allow_redirects=False, **kwargs
                ) as result:
                    location = result.headers.get("Location")
                    if result.headers.get("cf-mitigated", "").lower() == "challenge":
                        raise ExtractorError(f"{host} requires an interactive challenge")
                    if result.status >= 400:
                        raise ExtractorError(f"{host} returned HTTP {result.status}")
                    if allow_redirects and location and result.status in {301, 302, 303, 307, 308}:
                        url = player_urljoin(str(result.url), location)
                        continue
                    if prefix_bytes is not None:
                        content = await result.content.readexactly(prefix_bytes)
                        return HttpResponse(result.status, dict(result.headers), "", content, str(result.url))
                    body = bytearray()
                    async for chunk in result.content.iter_chunked(65536):
                        body.extend(chunk)
                        if len(body) > 2 * 1024 * 1024:
                            raise ExtractorError(f"{host} returned an oversized player response")
                    content = bytes(body)
                    return HttpResponse(
                        result.status,
                        dict(result.headers),
                        content.decode("utf-8", "replace"),
                        content,
                        str(result.url),
                    )
            except (aiohttp.ClientError, OSError, asyncio.TimeoutError, asyncio.IncompleteReadError) as exc:
                raise ExtractorError(f"Could not fetch player response from {host}: {type(exc).__name__}") from exc
        raise ExtractorError("Player returned too many redirects")
