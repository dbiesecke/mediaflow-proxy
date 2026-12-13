# Video extractor endpoint

## Video Extractor Endpoint

The extractor endpoint extracts direct video stream URLs from various video hosting services. It supports an optional file extension in the URL for better player compatibility.

### Supported extractors (`host` parameter)

Use these exact strings as the `host` query parameter. The canonical list is defined in [`mediaflow_proxy/extractors/factory.py`](https://github.com/mhdzumair/mediaflow-proxy/blob/main/mediaflow_proxy/extractors/factory.py) (`ExtractorFactory._extractors`).

The API uses case-sensitive provider names, such as `VidFast` and `Voe`.

| `host` value | Notes |
|---|---|
| `City` | |
| `Doodstream` | |
| `F16Px` | |
| `Fastream` | |
| `FileLions` | |
| `FileMoon` | |
| `FireStream` | `firestream.to`, `firestream.site`, and `frstream.life` watch or embed URLs |
| `Vidsonic` | `vidsonic.net/e/<id>` embed URLs |
| `Gupload` | GUpload player config for `.site`, `.xyz`, and `.io`. The URL generator defaults to HLS. MP4 requests require an MP4 source. |
| `LiveTV` | |
| `LuluStream` | |
| `Maxstream` | |
| `Mixdrop` | |
| `Okru` | ok.ru / odnoklassniki |
| `Sportsonline` | Sportsonline / Sportzonline live streams |
| `Streamtape` | |
| `StreamWish` | |
| `Supervideo` | |
| `TurboVidPlay` | |
| `Uqload` | |
| `Vavoo` | Vavoo.to streams |
| `VidFast` | vidfast.pro (ythd.org → cloudnestra.com chain) |
| `Veev` | `veev.to` embeds, MP4 |
| `VidHide` | `moflix-stream.click` embeds, HLS |
| `Vidmoly` | |
| `Vidoza` | |
| `Vinovo` | `vinovo.to` watch (`/d/<id>`) and embed (`/e/<id>`) links, MP4 |
| `VixCloud` | |
| `Vixeo` | `vixeo.io` embeds, HLS or MP4 according to player config |
| `Voe` | |
| `Aniworld` | Concrete AniWorld episodes, with German Dub before German Sub. |
| `Byse` | Byse embeds (`/e/<id>`) on `bysezejataos.com` and other Byse domains (e.g. `moflix-stream.link`). Runs the device attestation and proof-of-work captcha server-side. |
| `ContentSt` | `content.st/e/<id>` and `/v/<id>` embeds, HLS |
| `Peestream` | `peeplayer.com/e/<id>` embeds, HLS (video + primary audio) |
| `StreamCash` | `streamcash.to/embed/<id>` embeds, HLS or MP4 |
| `StreamOrigin` | `embedorigin.cc/e/<id>` embeds, HLS or MP4 |
| `sx` | SerienStream episodes. VOE first, then Vidoza or Vidmoly in the same language. Streamtape and Doodstream/PlayMogo are blocked. Use `extra_params` to select a supported hoster. |

### Endpoints

| Endpoint | Description |
|----------|-------------|
| `/extractor/video` | Base endpoint (generic, backward compatible) |
| `/extractor/video.m3u8` | HLS streams - helps ExoPlayer detect HLS |
| `/extractor/video.mp4` | MP4 streams |
| `/extractor/video.mkv` | MKV streams |
| `/extractor/video.ts` | MPEG-TS streams |
| `/extractor/video.webm` | WebM streams |
| `/extractor/video.avi` | AVI streams |

### Why Use Extensions?

Some video players (notably Android's ExoPlayer used in Stremio) determine the media source type from the URL before making any HTTP requests. Without the correct extension:

- ExoPlayer sees `/extractor/video?...` → Uses `ProgressiveMediaSource`
- ExoPlayer sees `/extractor/video.m3u8?...` → Uses `HlsMediaSource` ✓

For HLS streams, using the `.m3u8` extension ensures the player uses the correct HLS playback pipeline.

### Parameters

| Parameter | Required | Description |
|-----------|----------|-------------|
| `host` | Yes | Extractor host name (e.g., `TurboVidPlay`, `Vidoza`) |
| `d` | Yes | Destination URL (the video page URL to extract) |
| `api_password` | Yes* | API password (*if configured). Client code can send it as a header. |
| `redirect_stream` | No | If `true`, returns a 302 to verified direct media or a MediaFlow playback URL |

### Example Usage

**Get extraction result as JSON:**
```
GET /extractor/video?host=Vidoza&d=https://videzz.net/example.html&api_password=your_password
```

**Redirect directly to stream (for players):**
```
GET /extractor/video.m3u8?host=TurboVidPlay&d=https://turbovidhls.com/t/abc123&api_password=your_password&redirect_stream=true
```

This redirects to the proxied HLS manifest URL. The `.m3u8` suffix lets players like ExoPlayer select the HLS playback pipeline. When the server has an API password, the redirect uses an encrypted token.

See [local usage and playback checks](../usage.md) for authenticated examples and format selection.
