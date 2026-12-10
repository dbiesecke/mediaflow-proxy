import copy
import hashlib
import json
import logging
from typing import Annotated

from fastapi import APIRouter, Query, HTTPException, Request, Depends, BackgroundTasks
from fastapi.responses import RedirectResponse

from mediaflow_proxy.configs import settings
from mediaflow_proxy.extractors.base import ExtractorError
from mediaflow_proxy.extractors.direct_playback import can_redirect_direct, safe_direct_destination
from mediaflow_proxy.extractors.factory import ExtractorFactory
from mediaflow_proxy.extractors.sx import is_sx_episode
from mediaflow_proxy.schemas import ExtractorURLParams
from mediaflow_proxy.utils.cache_utils import (
    get_cached_extractor_result,
    set_cache_extractor_result,
)
from mediaflow_proxy.utils.http_utils import (
    DownloadError,
    encode_mediaflow_proxy_url,
    get_original_scheme,
    ProxyRequestHeaders,
    get_proxy_headers,
)
from mediaflow_proxy.utils.base64_utils import process_potential_base64_url
from mediaflow_proxy.utils.crypto_utils import encryption_handler
from mediaflow_proxy.utils import redis_utils

extractor_router = APIRouter()
logger = logging.getLogger(__name__)

# Cooldown duration for background refresh (2 minutes)
_REFRESH_COOLDOWN = 120

# Hosts where background refresh should be DISABLED
# These hosts generate unique CDN URLs per extraction - refreshing invalidates existing streams!
# When a new URL is extracted, the old URL becomes invalid and causes 509 errors.
_NO_BACKGROUND_REFRESH_HOSTS = frozenset(
    {
        "Vidoza",
        "Aniworld",  # May select Vidoza.
        "sx",  # Can select Vidoza, whose stream may be invalidated by a refresh.
        # Add other hosts here that generate unique per-extraction URLs
    }
)


async def refresh_extractor_cache(cache_key: str, extractor_params: ExtractorURLParams, extraction_headers: dict):
    """Asynchronously refreshes the extractor cache in the background."""
    try:
        logger.info("Background cache refresh started for %s", extractor_params.host)
        extractor = ExtractorFactory.get_extractor(extractor_params.host, extraction_headers)
        response = await extractor.extract(extractor_params.destination, **extractor_params.extra_params)
        await set_cache_extractor_result(cache_key, response)
        logger.info("Background cache refresh completed for %s", extractor_params.host)
    except Exception as e:
        logger.error("Background cache refresh failed for %s (%s)", extractor_params.host, type(e).__name__)


# Extension to content-type mapping for player compatibility
# When a player requests /extractor/video.m3u8, it can detect HLS from the URL
EXTRACTOR_EXT_CONTENT_TYPES = {
    "m3u8": "application/vnd.apple.mpegurl",
    "m3u": "application/vnd.apple.mpegurl",
    "mp4": "video/mp4",
    "mkv": "video/x-matroska",
    "ts": "video/mp2t",
    "avi": "video/x-msvideo",
    "webm": "video/webm",
}


async def _extract_url_impl(
    extractor_params: ExtractorURLParams,
    request: Request,
    background_tasks: BackgroundTasks,
    proxy_headers: ProxyRequestHeaders,
    ext: str | None = None,
):
    """
    Core extraction logic shared by all extractor endpoints.

    Args:
        extractor_params: Extraction parameters from query string
        request: FastAPI request object
        background_tasks: Background task manager
        proxy_headers: Proxy headers from request
        ext: Optional file extension hint for player compatibility (e.g., "m3u8", "mp4")
    """
    try:
        # Process potential base64 encoded destination URL
        processed_destination = process_potential_base64_url(extractor_params.destination)
        extractor_params.destination = processed_destination

        if extractor_params.host == "Voe" and is_sx_episode(processed_destination):
            extractor_params.host = "sx"
            extractor_params.extra_params = {"provider": "Voe"}
        is_episode = extractor_params.host in {"sx", "Aniworld"}
        extra_params = extractor_params.extra_params
        extraction_headers = {k: v for k, v in proxy_headers.request.items() if k not in {"range", "if-range"}}
        if is_episode:
            extra_params = {**extra_params, "extension": ext}
            extraction_headers = {"user-agent": proxy_headers.request.get("user-agent", settings.user_agent)}

        cache_input = json.dumps(
            [
                extractor_params.model_dump(exclude={"redirect_stream", "max_res", "no_proxy"}),
                extra_params,
                extraction_headers,
            ],
            sort_keys=True,
        )
        cache_version = (
            "v4" if extractor_params.host == "sx" and {"language", "providers"} & extra_params.keys() else "v3"
        )
        cache_key = f"extractor:{cache_version}:{hashlib.sha256(cache_input.encode()).hexdigest()}"

        # Extractor results are resolved via the pod's outgoing IP and may not
        # be valid when served from a different pod.  Namespace the cache and
        # all associated coordination keys so each pod operates on its own
        # partition of the shared Redis.  On single-instance deployments (no
        # CACHE_NAMESPACE env var) make_instance_key() is a no-op.
        instance_cache_key = redis_utils.make_instance_key(cache_key)

        response = await get_cached_extractor_result(instance_cache_key)

        if response:
            logger.info("Serving cached extraction for %s", extractor_params.host)
            # Schedule a background refresh, but only if:
            # 1. The host is NOT in the no-refresh list (hosts with unique per-extraction URLs)
            # 2. The cooldown has elapsed (prevents flooding upstream)
            #
            # WARNING: For hosts like Vidoza, background refresh is DANGEROUS!
            # Each extraction generates a unique CDN URL. Refreshing invalidates the
            # old URL, causing 509 errors for clients still using it.
            if extractor_params.host not in _NO_BACKGROUND_REFRESH_HOSTS:
                cooldown_key = f"extractor_refresh:{instance_cache_key}"
                if await redis_utils.check_and_set_cooldown(cooldown_key, _REFRESH_COOLDOWN):
                    background_tasks.add_task(
                        refresh_extractor_cache, instance_cache_key, extractor_params, extraction_headers
                    )
            else:
                logger.debug(f"Skipping background refresh for {extractor_params.host} (unique CDN URLs)")
        else:
            # Use Redis-based in-flight tracking for cross-worker deduplication.
            # If another worker is already extracting, wait for them to finish.
            inflight_key = f"extractor:{instance_cache_key}"

            if not await redis_utils.mark_inflight(inflight_key, ttl=60):
                # Another worker is extracting - wait for them to finish and check cache
                logger.info("Waiting for in-flight extraction for %s", extractor_params.host)
                if await redis_utils.wait_for_completion(inflight_key, timeout=30.0):
                    # Extraction completed, check cache
                    response = await get_cached_extractor_result(instance_cache_key)
                    if response:
                        logger.info("Serving cached extraction after wait for %s", extractor_params.host)

            if response is None:
                # We either marked it as in-flight (first) or waited and still no cache hit.
                # Use Redis lock to ensure only one worker extracts at a time.
                if await redis_utils.acquire_lock(f"extractor_lock:{instance_cache_key}", ttl=30, timeout=30.0):
                    try:
                        # Re-check cache after acquiring lock - another worker may have populated it
                        response = await get_cached_extractor_result(instance_cache_key)
                        if response:
                            logger.info("Serving cached extraction after lock for %s", extractor_params.host)
                        else:
                            logger.info("Fetching fresh extraction for %s", extractor_params.host)
                            try:
                                extractor = ExtractorFactory.get_extractor(extractor_params.host, extraction_headers)
                                response = await extractor.extract(extractor_params.destination, **extra_params)
                                await set_cache_extractor_result(instance_cache_key, response)
                            except Exception:
                                raise
                    finally:
                        await redis_utils.release_lock(f"extractor_lock:{instance_cache_key}")
                        await redis_utils.clear_inflight(inflight_key)
                else:
                    # Lock timeout - try to serve from cache anyway
                    response = await get_cached_extractor_result(instance_cache_key)
                    if not response:
                        raise HTTPException(status_code=503, detail="Extraction in progress, please retry")

        # Deep copy so each concurrent request gets its own dict to mutate
        # (pop mediaflow_endpoint, update request_headers, etc.)
        response = copy.deepcopy(response)
        sx_language = response.pop("sx_language", None)

        # Preserve the Referer selected by the player across cache hits and redirects.
        playback_headers = {k.lower(): v for k, v in response.get("request_headers", {}).items()}
        if not is_episode:
            referer = playback_headers.get("referer")
            playback_headers.update(proxy_headers.request)
            if referer:
                playback_headers["referer"] = referer
        response["request_headers"] = playback_headers
        endpoint = response.pop("mediaflow_endpoint")
        if extractor_params.host == "Gupload" and ext == "mp4" and endpoint != "proxy_stream_endpoint":
            raise HTTPException(status_code=400, detail="GUpload: this player exposes HLS only")
        response["mediaflow_proxy_url"] = str(request.url_for(endpoint).replace(scheme=get_original_scheme(request)))
        response["query_params"] = response.get("query_params", {})
        # Add API password to query params
        response["query_params"]["api_password"] = request.query_params.get("api_password")

        if "max_res" in request.query_params:
            response["query_params"]["max_res"] = request.query_params.get("max_res")

        if "no_proxy" in request.query_params:
            response["query_params"]["no_proxy"] = request.query_params.get("no_proxy")

        # Some extractors return force_playlist_proxy as top-level metadata for internal
        # manifest processing. Redirect URL encoding expects it in query params.
        if response.pop("force_playlist_proxy", False):
            response["query_params"]["force_playlist_proxy"] = "1"

        if extractor_params.redirect_stream:
            destination = response["destination_url"]
            redirect_headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
            if sx_language:
                if not encryption_handler:
                    raise HTTPException(status_code=503, detail="SerienStream: signed playback is unavailable")
                redirect_headers["X-MediaFlow-SX-Language"] = sx_language
            proxy_options = set(response["query_params"]) - {"api_password", "max_res", "no_proxy"}
            explicit_headers = any(key.lower().startswith(("h_", "r_", "rp_")) for key in request.query_params)
            max_res = extractor_params.max_res or str(response["query_params"].get("max_res", "")).lower() in {
                "true",
                "1",
                "yes",
                "on",
                "y",
                "t",
            }
            if (
                not sx_language
                and not proxy_options
                and not (max_res and endpoint == "hls_manifest_proxy")
                and not explicit_headers
                and not (proxy_headers.response or proxy_headers.propagate or proxy_headers.remove)
                and not any(
                    response.get(key)
                    for key in (
                        "stream_transformer",
                        "propagate_response_headers",
                        "remove_response_headers",
                        "expiration",
                        "ip",
                        "filename",
                    )
                )
                and safe_direct_destination(destination)
                and await can_redirect_direct(destination, endpoint)
            ):
                return RedirectResponse(url=destination, status_code=302, headers=redirect_headers)
            encode_args = {
                key: response[key]
                for key in (
                    "mediaflow_proxy_url",
                    "endpoint",
                    "destination_url",
                    "query_params",
                    "request_headers",
                    "propagate_response_headers",
                    "remove_response_headers",
                    "encryption_handler",
                    "expiration",
                    "ip",
                    "filename",
                    "stream_transformer",
                )
                if key in response
            }
            if encryption_handler:
                encode_args["query_params"]["api_password"] = settings.api_password
                encode_args["encryption_handler"] = encryption_handler
            if proxy_headers.propagate:
                encode_args["propagate_response_headers"] = {
                    **encode_args.get("propagate_response_headers", {}),
                    **proxy_headers.propagate,
                }
            if proxy_headers.remove:
                encode_args["remove_response_headers"] = list(
                    dict.fromkeys([*encode_args.get("remove_response_headers", []), *proxy_headers.remove])
                )
            stream_url = encode_mediaflow_proxy_url(
                **encode_args,
                response_headers=proxy_headers.response,
            )
            return RedirectResponse(url=stream_url, status_code=302, headers=redirect_headers)

        return response

    except HTTPException:
        raise
    except DownloadError as e:
        logger.warning("Extraction failed for %s (%s)", extractor_params.host, type(e).__name__)
        raise HTTPException(status_code=e.status_code, detail=str(e))
    except ExtractorError as e:
        logger.warning("Extraction failed for %s (%s)", extractor_params.host, type(e).__name__)
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error("Extraction failed for %s (%s)", extractor_params.host, type(e).__name__)
        raise HTTPException(status_code=500, detail="Extraction failed")


EXTRACTOR_RESPONSES = {
    302: {
        "description": "Redirect to verified direct media or a MediaFlow playback URL.",
        "headers": {
            "Location": {"schema": {"type": "string", "format": "uri"}},
            "X-MediaFlow-SX-Language": {
                "description": "Episode language group confirmed for a signed sx redirect with language selection.",
                "schema": {"type": "string", "enum": ["de", "de-sub"]},
            },
        },
    }
}


@extractor_router.head("/video", responses=EXTRACTOR_RESPONSES)
@extractor_router.get("/video", responses=EXTRACTOR_RESPONSES)
async def extract_url(
    extractor_params: Annotated[ExtractorURLParams, Query()],
    request: Request,
    background_tasks: BackgroundTasks,
    proxy_headers: Annotated[ProxyRequestHeaders, Depends(get_proxy_headers)],
):
    """Resolve a supported embed or episode. Return extractor metadata or a playback redirect."""
    return await _extract_url_impl(extractor_params, request, background_tasks, proxy_headers)


@extractor_router.head("/video.{ext}", responses=EXTRACTOR_RESPONSES)
@extractor_router.get("/video.{ext}", responses=EXTRACTOR_RESPONSES)
async def extract_url_with_extension(
    ext: str,
    extractor_params: Annotated[ExtractorURLParams, Query()],
    request: Request,
    background_tasks: BackgroundTasks,
    proxy_headers: Annotated[ProxyRequestHeaders, Depends(get_proxy_headers)],
):
    """Resolve an embed or episode with a file extension for player compatibility. AniWorld accepts .m3u8, .m3u and .mp4."""
    ext_lower = ext.lower()
    if ext_lower not in EXTRACTOR_EXT_CONTENT_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported extension: .{ext}. Supported: {', '.join('.' + e for e in EXTRACTOR_EXT_CONTENT_TYPES.keys())}",
        )

    return await _extract_url_impl(extractor_params, request, background_tasks, proxy_headers, ext=ext_lower)
