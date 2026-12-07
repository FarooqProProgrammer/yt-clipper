"""License-aware media asset discovery for Clipcraft AI agents.

Provider: Wikimedia Commons via its public MediaWiki API (no API key required).

Design goals
------------
* Expose exactly two operations: ``search_assets`` and ``fetch_asset``.
* Every result carries ``id``, ``title``, ``url``, ``thumbnail``, ``mime``,
  ``license``, ``attribution`` and ``sourcePage``.
* Only raster images and video are allowed; unlicensed content is excluded.
* Strict limits on query length and result count.
* SSRF-safe id lookup: asset ids are numeric Wikimedia page ids
  (``wikimedia_commons:<pageid>``), never treated as URLs. Media URLs are only
  accepted from ``upload.wikimedia.org`` / ``commons.wikimedia.org``.
* Core functions accept an injected ``httpx`` transport so they can be tested
  offline with a fake transport; no arbitrary URL fetching is performed.

Integration notes for the Python agent orchestrator
---------------------------------------------------
Run as an MCP server (stdio):

    pip install mcp>=1.2          # required runtime; NOT already a dependency
    python backend/asset_mcp.py   # exposes search_assets / fetch_asset as MCP tools

If ``mcp`` is unavailable, ``asset_mcp.build_server()`` returns ``None`` and only
the direct core functions work; importing ``asset_catalog`` never requires ``mcp``.

Core functions (offline-testable via ``transport=``):

    search_assets(query, kind="image", limit=10, *, transport=None)
    fetch_asset(asset_id, *, transport=None)

Example agent usage:

    from asset_catalog import search_assets, fetch_asset
    assets = search_assets("sunrise over mountains", kind="image", limit=5)
    for asset in assets:
        print(asset["id"], asset["title"], asset["license"], asset["sourcePage"])
    detail = fetch_asset(assets[0]["id"])   # re-resolve via provider only

Result keys: id, title, url, thumbnail, mime, kind, license, licenseUrl,
attribution, attributionRequired, sourcePage, provider, width, height.
"""

from __future__ import annotations

import html
import re
from typing import Any, Mapping
from urllib.parse import quote, urlsplit

import httpx

PROVIDER = "wikimedia_commons"
API_ENDPOINT = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "ClipcraftAssetMCP/1.0 (https://example.invalid/clipcraft; contact@example.invalid)"

DEFAULT_LIMIT = 10
MAX_LIMIT = 25
MAX_QUERY_LENGTH = 300
REQUEST_TIMEOUT = 20.0

KINDS = ("image", "video")

# Raster images only (no SVG/other vector formats) and web-friendly video.
RASTER_IMAGE_MIMES = frozenset({
    "image/apng", "image/avif", "image/bmp", "image/gif", "image/jpeg",
    "image/png", "image/tiff", "image/webp", "image/x-ms-bmp",
})
VIDEO_MIMES = frozenset({
    "application/ogg", "video/mp4", "video/mpeg", "video/ogg",
    "video/quicktime", "video/webm", "video/x-matroska",
})
ALLOWED_MIMES = RASTER_IMAGE_MIMES | VIDEO_MIMES

# Media is only ever consumed from these hosts; everything else is dropped.
ALLOWED_ASSET_HOSTS = frozenset({"upload.wikimedia.org", "commons.wikimedia.org"})

_TAG_RE = re.compile(r"<[^>]*>")
_WS_RE = re.compile(r"\s+")
_FREE_LICENSE_RE = re.compile(
    r"(cc0|cc[- ]?by|creative commons|\bpd\b|public domain|gfdl|gpl|free art|fal|no restrictions|copyrighted free use)",
    re.IGNORECASE,
)
_NONFREE_LICENSE_RE = re.compile(
    r"(fair use|non[- ]?free|nonfree|all rights reserved|unlicensed|unknown license)",
    re.IGNORECASE,
)

_ID_PREFIX = PROVIDER + ":"


class AssetError(ValueError):
    """Invalid input or an asset that cannot be used."""


class AssetNotFound(AssetError):
    """The requested asset id does not resolve to a usable asset."""


class AssetProviderError(RuntimeError):
    """The media provider request failed."""


def _strip_html(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    text = _TAG_RE.sub(" ", value)
    text = html.unescape(text)
    text = _WS_RE.sub(" ", text).strip()
    return text or None


def _meta_value(extmetadata: Any, key: str) -> str | None:
    if not isinstance(extmetadata, Mapping):
        return None
    entry = extmetadata.get(key)
    value = entry.get("value") if isinstance(entry, Mapping) else entry
    if not isinstance(value, str):
        return None
    return _strip_html(value)


def _safe_http_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value:
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https"):
        return None
    if not parts.hostname:
        return None
    return value


def _safe_asset_url(value: Any) -> str | None:
    url = _safe_http_url(value)
    if url is None:
        return None
    host = urlsplit(url).hostname
    if host is None or host.lower() not in ALLOWED_ASSET_HOSTS:
        return None
    return url


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _validate_query(query: str) -> str:
    if not isinstance(query, str):
        raise AssetError("query must be a string")
    q = query.strip()
    if not q:
        raise AssetError("query must not be empty")
    if len(q) > MAX_QUERY_LENGTH:
        raise AssetError(f"query must be at most {MAX_QUERY_LENGTH} characters")
    return q


def _validate_kind(kind: str) -> str:
    if kind not in KINDS:
        raise AssetError(f"kind must be one of {', '.join(KINDS)}")
    return kind


def _validate_limit(limit: int) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise AssetError("limit must be an integer")
    if limit < 1:
        raise AssetError("limit must be at least 1")
    return min(limit, MAX_LIMIT)


def _parse_asset_id(asset_id: str) -> int:
    if not isinstance(asset_id, str):
        raise AssetError("asset_id must be a string")
    prefix, sep, raw = asset_id.partition(":")
    if not sep or prefix != PROVIDER:
        raise AssetError(f"asset_id must use the '{PROVIDER}' provider")
    if not raw or not raw.isdigit():
        raise AssetError("asset_id must be a numeric provider page id")
    pageid = int(raw)
    if pageid <= 0:
        raise AssetError("asset_id page id must be positive")
    return pageid


def _mime_allowed(mime: str, kind: str | None) -> bool:
    if kind == "image":
        return mime in RASTER_IMAGE_MIMES
    if kind == "video":
        return mime in VIDEO_MIMES
    return mime in ALLOWED_MIMES


def _parse_license(extmetadata: Any) -> dict[str, Any] | None:
    """Return license/attribution info only for recognizably free licenses."""
    short = _meta_value(extmetadata, "LicenseShortName")
    if not short:
        return None
    usage = _meta_value(extmetadata, "UsageTerms") or ""
    if _NONFREE_LICENSE_RE.search(short) or _NONFREE_LICENSE_RE.search(usage):
        return None
    if not _FREE_LICENSE_RE.search(short):
        return None  # unlicensed / unknown -> exclude rather than guess
    license_url = _meta_value(extmetadata, "LicenseUrl")
    if license_url is not None and _safe_http_url(license_url) is None:
        license_url = None
    attribution = (
        _meta_value(extmetadata, "Attribution")
        or _meta_value(extmetadata, "Artist")
        or _meta_value(extmetadata, "Credit")
    )
    attribution_required = (
        _meta_value(extmetadata, "AttributionRequired") or ""
    ).strip().lower() in {"true", "yes", "1"}
    return {
        "license": short[:200],
        "licenseUrl": license_url,
        "attribution": (attribution[:500] if attribution else None),
        "attributionRequired": attribution_required,
    }


def _source_page_url(title: str) -> str | None:
    title = title.strip()
    if not title.lower().startswith("file:"):
        return None
    slug = title.replace(" ", "_")
    return "https://commons.wikimedia.org/wiki/" + quote(slug, safe="()_:,.!~*'-/")  # noqa: E501


def _to_asset(page: Any, kind: str | None) -> dict[str, Any] | None:
    if not isinstance(page, dict):
        return None
    pageid = page.get("pageid")
    if isinstance(pageid, bool) or not isinstance(pageid, int) or pageid <= 0:
        return None
    title = page.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    info_list = page.get("imageinfo")
    if not isinstance(info_list, list) or not info_list:
        return None
    info = info_list[0]
    if not isinstance(info, dict):
        return None
    mime = info.get("mime")
    if not isinstance(mime, str):
        return None
    mime = mime.strip().lower()
    if not _mime_allowed(mime, kind):
        return None
    license_info = _parse_license(info.get("extmetadata"))
    if license_info is None:
        return None
    url = _safe_asset_url(info.get("url"))
    if url is None:
        return None
    thumbnail = _safe_asset_url(info.get("thumburl")) or url
    source_page = _source_page_url(title)
    if source_page is None:
        return None
    return {
        "id": f"{PROVIDER}:{pageid}",
        "title": title.strip(),
        "url": url,
        "thumbnail": thumbnail,
        "mime": mime,
        "kind": "video" if mime in VIDEO_MIMES else "image",
        "license": license_info["license"],
        "licenseUrl": license_info["licenseUrl"],
        "attribution": license_info["attribution"],
        "attributionRequired": license_info["attributionRequired"],
        "sourcePage": source_page,
        "provider": PROVIDER,
        "width": _int_or_none(info.get("width")),
        "height": _int_or_none(info.get("height")),
    }


def _search_params(query: str, kind: str, limit: int) -> dict[str, Any]:
    filetype = "video" if kind == "video" else "bitmap"
    return {
        "action": "query",
        "format": "json",
        "formatversion": "2",
        "generator": "search",
        "gsrsearch": f"{query} filetype:{filetype}",
        "gsrnamespace": "6",
        "gsrlimit": str(limit),
        "prop": "imageinfo",
        "iiprop": "url|mime|size|extmetadata|canonicaltitle",
        "iiurlwidth": "400",
    }


def _fetch_params(pageid: int) -> dict[str, Any]:
    return {
        "action": "query",
        "format": "json",
        "formatversion": "2",
        "pageids": str(pageid),
        "prop": "imageinfo",
        "iiprop": "url|mime|size|extmetadata|canonicaltitle",
        "iiurlwidth": "400",
    }


def _http_client(transport: httpx.BaseTransport | None, timeout: float) -> httpx.Client:
    kwargs: dict[str, Any] = {
        "timeout": timeout,
        "headers": {"User-Agent": USER_AGENT, "Accept": "application/json"},
    }
    if transport is not None:
        kwargs["transport"] = transport
    return httpx.Client(**kwargs)


def _get(client: httpx.Client, params: dict[str, Any]) -> dict[str, Any]:
    try:
        response = client.get(API_ENDPOINT, params=params)
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise AssetProviderError(f"Provider request failed: {exc}") from exc
    if not isinstance(data, dict):
        raise AssetProviderError("Provider returned invalid JSON")
    return data


def _parse_pages(data: dict[str, Any]) -> list[dict[str, Any]]:
    query = data.get("query")
    if not isinstance(query, dict):
        return []
    pages = query.get("pages")
    if pages is None:
        return []
    if isinstance(pages, dict):
        page_list = list(pages.values())
    elif isinstance(pages, list):
        page_list = pages
    else:
        raise AssetProviderError("Provider returned invalid pages")
    page_list = sorted(
        page_list,
        key=lambda page: page.get("index", 0) if isinstance(page, dict) else 0,
    )
    return page_list


def _parse_search(data: Any, kind: str, limit: int) -> list[dict[str, Any]]:
    assets: list[dict[str, Any]] = []
    for page in _parse_pages(data):
        asset = _to_asset(page, kind)
        if asset is not None:
            assets.append(asset)
        if len(assets) >= limit:
            break
    return assets


def search_assets(
    query: str,
    kind: str = "image",
    limit: int = DEFAULT_LIMIT,
    *,
    transport: httpx.BaseTransport | None = None,
    timeout: float = REQUEST_TIMEOUT,
) -> list[dict[str, Any]]:
    """Search Wikimedia Commons for openly licensed raster images or videos.

    ``kind`` is ``"image"`` (raster only) or ``"video"``. ``limit`` is clamped
    to ``[1, MAX_LIMIT]``. Passing a fake ``httpx`` transport makes this run
    entirely offline.
    """
    q = _validate_query(query)
    kind = _validate_kind(kind)
    limit = _validate_limit(limit)
    provider_limit = min(limit * 4, MAX_LIMIT)
    client = _http_client(transport, timeout)
    try:
        data = _get(client, _search_params(q, kind, provider_limit))
    finally:
        client.close()
    return _parse_search(data, kind, limit)


def fetch_asset(
    asset_id: str,
    *,
    transport: httpx.BaseTransport | None = None,
    timeout: float = REQUEST_TIMEOUT,
) -> dict[str, Any]:
    """Resolve a single asset by its provider-scoped id.

    The id is looked up via the media provider only; arbitrary URLs are never
    accepted or fetched. Raises :class:`AssetNotFound` when the id does not
    resolve to a supported licensed image or video.
    """
    pageid = _parse_asset_id(asset_id)
    client = _http_client(transport, timeout)
    try:
        data = _get(client, _fetch_params(pageid))
    finally:
        client.close()
    pages = _parse_pages(data)
    if not pages:
        raise AssetNotFound(f"Asset not found: {asset_id}")
    page = pages[0] if isinstance(pages[0], dict) else None
    if page is None:
        raise AssetNotFound(f"Asset not found: {asset_id}")
    asset = _to_asset(page, None)
    if asset is None:
        raise AssetNotFound(f"Asset is not a supported licensed image or video: {asset_id}")
    return asset
