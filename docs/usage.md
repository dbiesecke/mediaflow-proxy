# MediaFlow Proxy usage

## Run with Docker

```bash
export API_PASSWORD='replace-with-a-strong-password'
docker run --rm -p 8888:8888 -e API_PASSWORD ghcr.io/dbiesecke/mediaflow-proxy:latest
```

GitHub Actions publishes one image for Linux AMD64 and ARM64. Builds from `main` update `latest`. Each build adds a `sha-<commit>` tag, and a published GitHub release adds its release tag.

For a pinned deployment, select a published tag from the [container package](https://github.com/dbiesecke/mediaflow-proxy/pkgs/container/mediaflow-proxy). [Source version 2.4.4](https://github.com/dbiesecke/mediaflow-proxy/tree/2.4.4) adds the [SerienStream language selection](#resolve-a-serienstream-episode) required by Buchclub 0.1.55. Use `ghcr.io/dbiesecke/mediaflow-proxy:2.4.9` for the latest versioned SerienStream behavior. The [OpenAPI 3.1.1 contract](../openapi.yaml) documents the options and the signed redirect.

[Docker workflow](https://github.com/dbiesecke/mediaflow-proxy/actions/workflows/main.yml) · [Container package](https://github.com/dbiesecke/mediaflow-proxy/pkgs/container/mediaflow-proxy)

Start the local development server with Python 3.13 and the locked dependencies:

```bash
uv sync --locked --python 3.13
uv run --no-sync uvicorn mediaflow_proxy.main:app --host 127.0.0.1 --port 8888 --no-access-log
```

See [endpoint overview](usage/overview.md) for direct media, HLS and DASH proxying. The running server serves its generated OpenAPI 3.1.1 document at `/openapi.json` and Swagger UI at `/docs`.

## Public API documentation

Set `DISABLE_DOCS=false` to serve Swagger UI at `/docs`, ReDoc at `/redoc`, and the OpenAPI 3.1.1 schema at `/openapi.json`. These routes are public in MediaFlow even when `API_PASSWORD` is configured. If your reverse proxy requires authentication, allow unauthenticated GET requests for those exact paths and for `/docs/oauth2-redirect`. Use exact path rules so the documentation exception applies only to those routes.

For requests to the extractor, MediaFlow accepts `api_password` as a query parameter or header and compares the decoded value case-sensitively against the server's `API_PASSWORD`. FastAPI responds with HTTP 403 and `{"detail":"Could not validate credentials"}` for a missing or invalid password. If the public URL responds with HTTP 401, check the authentication rules at the reverse proxy and any other gateway in front of MediaFlow.

On MediaFlow Proxy Light, `GET /health` returns the text `OK` and missing or invalid extractor credentials return HTTP 401 with `{"error":"Invalid or missing authentication"}`. In that implementation, compare the query credential with `APP__AUTH__API_PASSWORD` (or `[auth].api_password` in TOML). The Python application's Swagger, ReDoc and schema routes require a Python instance or a separately hosted schema and documentation UI.

## Resolve a video host

Use a concrete embed or watch URL as `d` and URL-encode its full value. For a URL that uses a fragment as the video ID, encode `#` as part of the parameter. Browsers otherwise treat the fragment as part of the MediaFlow URL and omit it from the HTTP request. See [extractor parameters and provider names](usage/extractor.md).

For an authenticated instance, set `MEDIAFLOW_API_PASSWORD` in your local environment and send it as the `api_password` header. This example returns extraction metadata:

```bash
curl --get 'http://127.0.0.1:8888/extractor/video' \
  --header "api_password: $MEDIAFLOW_API_PASSWORD" \
  --data-urlencode 'host=FireStream' \
  --data-urlencode 'd=https://firestream.to/e/example'
```

Add `--data-urlencode 'redirect_stream=true'` for a 302 to verified direct media or to MediaFlow. Direct playback is checked from the server with a short timeout and without provider headers. MediaFlow handles header overrides, HLS resolution selection, and streams whose direct playback cannot be verified. With `API_PASSWORD` configured, the proxy redirect carries an encrypted playback token. The default response is JSON. See the [Extractor OpenAPI 3.1.1 contract](../openapi.yaml) and [URL generation](usage/url-params-and-encoding.md#generating-urls) for expiry or IP binding.

| Provider | Playback route |
|----------|----------------|
| FireStream | Use `/extractor/video` for watch and embed links. The player response determines HLS or MP4. |
| Vidsonic | Use `/extractor/video` with `vidsonic.net/e/<id>` to follow the player format. |
| Veev | Use `/extractor/video.mp4`. Keep extraction and media requests on the same egress IP. |
| GUpload | The URL generator defaults to HLS via `/extractor/video.m3u8`. Use `/extractor/video` to follow the source format or select `.mp4` explicitly for an MP4 source. |
| VOE | Use `/extractor/video.m3u8` or the generic extractor route. |
| AniWorld | Use `host=Aniworld` and a concrete episode URL. |
| SerienStream | Use `host=sx` and `/extractor/video` to follow the selected hoster's format. |
| Vinovo | Use `/extractor/video.mp4` with `vinovo.to/d/<id>` or `vinovo.to/e/<id>`. Read `destination_url` for direct MP4 access. |
| Vixeo | Use `/extractor/video`. The embed declares the media format. |
| VidHide on `moflix-stream.click` | Use `/extractor/video.m3u8`. The proxy removes the PNG wrapper from MPEG-TS segments. |
| FileMoon-compatible `moflix-stream.link` | Pass `host=FileMoon` for the `/e/<id>` player. |
| Byse | Use `host=Byse` with a Byse embed (`bysezejataos.com/e/<id>` or any domain running the Byse frontend). Extraction solves the player's device attestation and proof-of-work captcha server-side; the first extraction can take a while. |
| ContentSt | Use `host=ContentSt` with `content.st/e/<id>` (or `/v/<id>`). |
| Peestream | Use `host=Peestream` with `peeplayer.com/e/<id>`. Plays the video plus the muxed primary audio track. |
| StreamCash | Use `host=StreamCash` with `streamcash.to/embed/<id>`. |
| StreamOrigin | Use `host=StreamOrigin` with `embedorigin.cc/e/<id>` (or `streamorigin.cc`). |

Starting with [MediaFlow Proxy 2.4.7](https://github.com/dbiesecke/mediaflow-proxy/releases/tag/2.4.7), the `FireStream` extractor resolves relative player media URLs, `Uqload` unpacks packed player pages and returns HLS, and `Vidmoly` accepts embed URLs with or without the `.html` suffix.

Starting with [MediaFlow Proxy 2.4.6](https://github.com/dbiesecke/mediaflow-proxy/releases/tag/2.4.6), the `FileMoon` extractor handles both legacy and version-indexed public player responses. It proxies the HLS source advertised by FileMoon. The `.mp4` extractor suffix is a format hint and does not convert HLS to MP4.

For a playback check, follow the redirect and request a small byte range for MP4. Confirm the content type and MP4 signature. For HLS, confirm `#EXTM3U`, follow any variant playlist and check a segment. Check the destination type and verify media bytes from the playback client. A server-side probe cannot establish reachability from the client IP.

A hoster or player API HTTP 404 can indicate an unavailable video. Preserve the stage when recording 403, 502, TLS or timeout results. A signing failure occurs before the proxy can fetch the target. Keep query credentials and playback tokens out of logs and shared reports.

## Resolve an AniWorld episode

Use `host=Aniworld` with `/anime/<slug>/staffel-N/episode-N` or the legacy `/anime/stream/<slug>/staffel-N/episode-N` path. Series and season pages do not identify a playable episode. MediaFlow tries German Dub before German Sub and supports VOE, Vidmoly, FileMoon and Vidoza when listed by the episode.

```bash
curl -sS -G 'http://localhost:8888/extractor/video' \
  -H 'api_password: YOUR_PASSWORD' \
  --data-urlencode 'host=Aniworld' \
  --data-urlencode 'd=https://aniworld.to/anime/stream/dororo/staffel-1/episode-5' \
  --data-urlencode 'redirect_stream=true' \
  --data-urlencode 'max_res=true'
```

Use `-i` to inspect the redirect. In a separate request, follow the returned Location without the original password header. Keep signed playback URLs private. Set `extra_params={"provider":"Voe"}` to select a specific hoster.

## Resolve a SerienStream episode

Use the format-neutral extractor endpoint so MediaFlow can serve HLS for VOE and Vidmoly or a file stream for Vidoza. `sx` tries VOE first, then Vidoza or Vidmoly in page order for the same language when the page marks it. `sx` blocks Streamtape and Doodstream, including PlayMogo.

```bash
episode='https://serienstream.to/serie/dexter-wiedererwachen/staffel-1/episode-5'

curl --silent --show-error --get 'http://127.0.0.1:8888/extractor/video' \
  --header "api_password: $MEDIAFLOW_API_PASSWORD" \
  --data-urlencode 'host=sx' \
  --data-urlencode "d=$episode"
```

Add `--data-urlencode 'extra_params={"provider":"Vidoza"}'` to require Vidoza when an episode lists it. On `/extractor/video.m3u8` and `/extractor/video.mp4` MediaFlow filters the selection to that format. Add `redirect_stream=true` to get a playback redirect. Interactive challenges appear as extractor errors. The `sx` player requests use direct HTTPS with public-address checks, including on redirects.

For Buchclub, sign `/extractor/video` through `/generate_url` with the episode as `destination_url` and the following `query_params`. Supply the API password through the configured signing request.

```json
{
  "host": "sx",
  "redirect_stream": "true",
  "extra_params": "{\"language\":\"de-preferred\",\"providers\":[\"voe\",\"vidoza\",\"vidmoly\"]}"
}
```

`providers` is an ordered, nonempty list of allowed hosters. It replaces the single `provider` option. `language` accepts `de` for German audio, `de-sub` for German subtitles, or `de-preferred` to select German subtitles only when the allowed hosters carry no German audio. **When omitted, `de-preferred` is used as the default.** Extraction retries stay within the selected language group. The signed playback redirect includes the confirmed language group as `sx_language` (`de` or `de-sub`) inside its encrypted playback token. This reflects the episode's source label. See the [OpenAPI contract](../openapi.yaml).

The VOE extractor supports player pages with an inline setup script between the JSON payload and the same-origin loader.

[Source version 2.4.5](https://github.com/dbiesecke/mediaflow-proxy/tree/2.4.5) includes this parser fix.

For an existing VOE mirror embed, use `host=Voe` with `h_referer` set to the episode page. `host=Voe` also accepts the episode itself and selects VOE explicitly.

```bash
curl --silent --show-error --get 'http://127.0.0.1:8888/extractor/video.m3u8' \
  --header "api_password: $MEDIAFLOW_API_PASSWORD" \
  --data-urlencode 'host=Voe' \
  --data-urlencode 'd=https://loritrainingstate.com/e/riyctzgagms4' \
  --data-urlencode "h_referer=$episode"
```

### Probe a SerienStream episode with ffprobe

Use the same User-Agent for extraction and probing. This example probes the episode through the MediaFlow HLS proxy.

```bash
user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
playback_url=$(curl --fail --silent --show-error --get 'http://127.0.0.1:8888/extractor/video.m3u8' \
  --header "api_password: $MEDIAFLOW_API_PASSWORD" \
  --data-urlencode 'host=sx' \
  --data-urlencode "d=$episode" \
  --data-urlencode 'extra_params={"provider":"Voe"}' \
  --data-urlencode "h_user-agent=$user_agent" \
  --data-urlencode 'redirect_stream=true' \
  --output /dev/null --write-out '%{redirect_url}') && test -n "$playback_url" &&
ffprobe -v error -rw_timeout 10000000 -user_agent "$user_agent" \
  -show_entries 'format=format_name:stream=codec_type,codec_name' -of json -i "$playback_url"
```

## Probe a Vinovo video with ffprobe

Pass the MP4 URL and `request_headers.user-agent` from the extractor JSON to `ffprobe`. Vinovo's CDN may reject the default `ffprobe` User-Agent. Resolve Vinovo again when you need a fresh URL because the CDN address is signed.

```bash
extraction=$(curl --fail --silent --show-error --get 'http://127.0.0.1:8888/extractor/video.mp4' \
  --header "api_password: $MEDIAFLOW_API_PASSWORD" \
  --data-urlencode 'host=Vinovo' \
  --data-urlencode 'd=https://vinovo.to/d/q771v9n5hejv2p5') &&
stream_url=$(jq -er '.destination_url' <<< "$extraction") &&
user_agent=$(jq -er '.request_headers["user-agent"]' <<< "$extraction") &&
ffprobe -v error -rw_timeout 10000000 -user_agent "$user_agent" \
  -show_entries 'format=format_name,duration:stream=index,codec_type,codec_name,width,height,channels:stream_tags=language' \
  -of json -i "$stream_url"
```

If the client cannot reach the CDN directly, use [URL generation](usage/url-params-and-encoding.md#generating-urls) with the extracted destination and request headers to create a `/proxy/stream` playback URL.
