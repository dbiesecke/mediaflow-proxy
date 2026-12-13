# MediaFlow Proxy

<div style="text-align: center;">
  <img src="https://cdn.githubraw.com/mhdzumair/mediaflow-proxy/main/mediaflow_proxy/static/logo.png" alt="MediaFlow Proxy Logo" width="200" style="border-radius: 15px;">
</div>

MediaFlow Proxy is a streaming proxy for HTTP(S), HLS (M3U8), and MPEG-DASH—including **ClearKey** DRM and real-time DASH-to-HLS conversion. It also supports IPTV (Xtream Codes), Acestream, Telegram media, transcoding, and advanced routing.

**Full documentation:** [mhdzumair.github.io/mediaflow-proxy](https://mhdzumair.github.io/mediaflow-proxy/) (built from the [`docs/`](docs/) folder with [MkDocs](https://www.mkdocs.org/) Material).

## Quick start

```bash
docker run -p 8888:8888 -e API_PASSWORD=your_password ghcr.io/dbiesecke/mediaflow-proxy:latest
```

[MediaFlow Proxy 2.4.9](https://github.com/dbiesecke/mediaflow-proxy/releases/tag/2.4.9) adds extractors for Byse, ContentSt, Peestream, StreamCash and StreamOrigin.

[MediaFlow Proxy 2.4.8](https://github.com/dbiesecke/mediaflow-proxy/releases/tag/2.4.8) carries the confirmed SerienStream language in the encrypted playback token.

[MediaFlow Proxy 2.4.7](https://github.com/dbiesecke/mediaflow-proxy/releases/tag/2.4.7) fixes FireStream relative player media URLs and Uqload packed-player extraction, and accepts Vidmoly embed URLs without the `.html` suffix.

[Source version 2.4.6](https://github.com/dbiesecke/mediaflow-proxy/tree/2.4.6) restores FileMoon extraction for version-indexed player responses. [Source version 2.4.5](https://github.com/dbiesecke/mediaflow-proxy/tree/2.4.5) restores VOE playback for player pages with an inline setup script before the loader. [Source version 2.4.4](https://github.com/dbiesecke/mediaflow-proxy/tree/2.4.4) adds German language selection for SerienStream and confirms the selection on signed playback redirects. See [SerienStream usage](docs/usage.md#resolve-a-serienstream-episode) and the [OpenAPI contract](openapi.yaml). For released image tags, see the [container package](https://github.com/dbiesecke/mediaflow-proxy/pkgs/container/mediaflow-proxy).

Swagger UI (`/docs`), ReDoc (`/redoc`), and the OpenAPI schema (`/openapi.json`) are public by default. See [public API documentation](docs/usage.md#public-api-documentation) for reverse proxy configuration.

> Prefer not to self-host? A managed MediaFlow Proxy instance is available via [ElfHosted](https://store.elfhosted.com/product/mediaflow-proxy-2x4k-booster/?utm_source=github&utm_medium=readme&utm_campaign=mediaflow-proxy-readme), bundled with debrid and Stremio addons in their streaming personal-stacks (7-day trial).

## Highlights

- DASH (ClearKey) to HLS, HLS manipulation, generic HTTP(S) proxy with custom headers  
- Xtream Codes API proxy, Acestream, Telegram (MTProto) streaming  
- Optional GPU transcoding (fMP4 H.264/AAC), pre-buffering, segment skip, stream transformers  
- Redis-backed rate limiting, encrypted URL generation, reverse-proxy–friendly forwarded headers
- Video extractors for FireStream, Vidsonic, Veev, GUpload, VOE, Vinovo, Vixeo, VidHide on `moflix-stream.click`, and Byse, ContentSt, Peestream, StreamCash, StreamOrigin. See the [Vinovo example for ffprobe](docs/usage.md#probe-a-vinovo-video-with-ffprobe). The URL generator defaults to HLS for GUpload.
- AniWorld episode URLs via `host=Aniworld`, with German Dub before German Sub. Playback redirects prefer verified direct media and fall back to MediaFlow. See the [AniWorld example](docs/usage.md#resolve-an-aniworld-episode) and [Extractor OpenAPI schema](openapi.yaml).
- SerienStream episode URLs via `host=sx`, with ordered hoster selection and optional German audio or subtitle selection. Signed redirects confirm the selected language group. The VOE parser accepts inline setup scripts between the player payload and loader. See the [episode and ffprobe examples](docs/usage.md#resolve-a-serienstream-episode).

## Docs and source

| Resource | Link |
|----------|------|
| User & operator manual | [Documentation site](https://mhdzumair.github.io/mediaflow-proxy/) |
| Local setup and extractor examples | [Usage guide](docs/usage.md) |
| Markdown sources | [`docs/`](docs/) in this repository |
| Build docs locally | `uv sync --group docs` then `uv run mkdocs serve` |

## High-throughput alternative ⚡

For lower memory usage and higher throughput — especially on constrained hardware (small VPS, NAS, Raspberry Pi) — see **[MediaFlow Proxy Light](https://github.com/mhdzumair/mediaflow-proxy-light)**, a Rust reimplementation that is fully API-compatible with this proxy. Benchmarks show 7–8× less memory, 1.7–3.4× less CPU per request, and up to 4× higher throughput. Existing tokens, encrypted URLs, and client integrations work without changes.

## Contributing

Contributions are welcome! see [Contributing](docs/community/contributing.md) in the docs and open a Pull Request on [GitHub](https://github.com/mhdzumair/mediaflow-proxy).

## License

[MIT License](LICENSE)

## Disclaimer

This project is for educational purposes only. The developers of MediaFlow Proxy are not responsible for any misuse of this software. Please ensure that you have the necessary permissions to access and use the media streams you are proxying.
