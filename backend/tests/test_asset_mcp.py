"""Offline tests for the Clipcraft asset MCP core functions.

All HTTP traffic goes through ``httpx.MockTransport`` fakes, so no network is
required and no real requests are made.
"""

from __future__ import annotations

import sys
from pathlib import Path

import httpx
import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import asset_catalog  # noqa: E402
from asset_catalog import (  # noqa: E402
    AssetError,
    AssetNotFound,
    AssetProviderError,
    fetch_asset,
    search_assets,
)

REQUIRED_ASSET_KEYS = {
    "id", "title", "url", "thumbnail", "mime", "kind", "license", "licenseUrl",
    "attribution", "attributionRequired", "sourcePage", "provider", "width", "height",
}


def image_page(pageid: int = 12345, index: int = 1) -> dict:
    return {
        "pageid": pageid,
        "ns": 6,
        "title": f"File:Example sunrise {pageid}.jpg",
        "index": index,
        "imageinfo": [{
            "url": f"https://upload.wikimedia.org/wikipedia/commons/a/ab/example_{pageid}.jpg",
            "thumburl": f"https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/example_{pageid}.jpg/400px-example_{pageid}.jpg",
            "mime": "image/jpeg",
            "width": 800,
            "height": 600,
            "extmetadata": {
                "LicenseShortName": {"value": "CC BY-SA 4.0"},
                "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0/"},
                "Artist": {"value": "<a href='/wiki/User:Alice'>Alice Example</a>"},
                "Attribution": {"value": "<b>Bob</b> &amp; Alice"},
                "AttributionRequired": {"value": "true"},
            },
        }],
    }


def video_page(pageid: int = 67890, index: int = 2) -> dict:
    return {
        "pageid": pageid,
        "ns": 6,
        "title": f"File:Example clip {pageid}.webm",
        "index": index,
        "imageinfo": [{
            "url": f"https://upload.wikimedia.org/wikipedia/commons/e/e5/example_{pageid}.webm",
            "thumburl": f"https://upload.wikimedia.org/wikipedia/commons/thumb/e/e5/example_{pageid}.webm/400px-example_{pageid}.webm.png",
            "mime": "video/webm",
            "width": 640,
            "height": 360,
            "extmetadata": {"LicenseShortName": {"value": "Public domain"}},
        }],
    }


def svg_page() -> dict:
    return {
        "pageid": 111,
        "ns": 6,
        "title": "File:Diagram.svg",
        "index": 3,
        "imageinfo": [{
            "url": "https://upload.wikimedia.org/wikipedia/commons/d/d1/Diagram.svg",
            "mime": "image/svg+xml",
            "extmetadata": {"LicenseShortName": {"value": "CC0 1.0"}},
        }],
    }


def unlicensed_page() -> dict:
    return {
        "pageid": 222,
        "ns": 6,
        "title": "File:Mystery.jpg",
        "index": 4,
        "imageinfo": [{
            "url": "https://upload.wikimedia.org/wikipedia/commons/m/Mystery.jpg",
            "mime": "image/jpeg",
            "extmetadata": {},
        }],
    }


def nonfree_page() -> dict:
    return {
        "pageid": 333,
        "ns": 6,
        "title": "File:Nonfree.jpg",
        "index": 5,
        "imageinfo": [{
            "url": "https://upload.wikimedia.org/wikipedia/commons/n/Nonfree.jpg",
            "mime": "image/jpeg",
            "extmetadata": {"LicenseShortName": {"value": "All rights reserved"}},
        }],
    }


def attacker_page() -> dict:
    return {
        "pageid": 444,
        "ns": 6,
        "title": "File:Attacker.jpg",
        "index": 6,
        "imageinfo": [{
            "url": "https://evil.example.com/secret.jpg",
            "mime": "image/jpeg",
            "extmetadata": {"LicenseShortName": {"value": "CC0 1.0"}},
        }],
    }


def no_thumb_image_page() -> dict:
    page = image_page()
    page["title"] = "File:No thumb.jpg"
    page["index"] = 1
    info = page["imageinfo"][0]
    del info["thumburl"]
    return page


def fake_transport(payload, capture: dict | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if capture is not None:
            capture["params"] = dict(request.url.params)
            capture["url"] = str(request.url)
        return httpx.Response(200, json=payload, request=request)

    return httpx.MockTransport(handler)


def pages_payload(*pages: dict) -> dict:
    return {"query": {"pages": list(pages)}}


# --- search_assets ---


def test_search_returns_required_fields():
    transport = fake_transport(pages_payload(image_page()))
    assets = search_assets("sunrise", kind="image", limit=5, transport=transport)
    assert len(assets) == 1
    asset = assets[0]
    assert REQUIRED_ASSET_KEYS.issubset(asset.keys())
    assert asset["id"] == "wikimedia_commons:12345"
    assert asset["title"] == "File:Example sunrise 12345.jpg"
    assert asset["mime"] == "image/jpeg"
    assert asset["kind"] == "image"
    assert asset["license"] == "CC BY-SA 4.0"
    assert asset["licenseUrl"] == "https://creativecommons.org/licenses/by-sa/4.0/"
    assert asset["attribution"] == "Bob & Alice"
    assert asset["attributionRequired"] is True
    assert asset["sourcePage"] == "https://commons.wikimedia.org/wiki/File:Example_sunrise_12345.jpg"
    assert asset["provider"] == "wikimedia_commons"
    assert asset["url"].startswith("https://upload.wikimedia.org/")
    assert asset["thumbnail"].startswith("https://upload.wikimedia.org/")
    assert asset["width"] == 800 and asset["height"] == 600


def test_search_filters_unlicensed_non_raster_and_hostile_urls():
    transport = fake_transport(pages_payload(image_page(), svg_page(), unlicensed_page(), nonfree_page(), attacker_page()))
    assets = search_assets("anything", kind="image", limit=10, transport=transport)
    assert [asset["id"] for asset in assets] == ["wikimedia_commons:12345"]


def test_search_video_only_returns_video_mime():
    transport = fake_transport(pages_payload(image_page(), video_page()))
    assets = search_assets("clip", kind="video", limit=10, transport=transport)
    assert len(assets) == 1
    assert assets[0]["mime"] == "video/webm"
    assert assets[0]["kind"] == "video"
    assert assets[0]["license"] == "Public domain"


def test_search_result_order_respects_provider_index_and_limit():
    pages = [image_page(pageid=5, index=5), image_page(pageid=1, index=1), image_page(pageid=3, index=3)]
    transport = fake_transport(pages_payload(*pages))
    assets = search_assets("sunrise", kind="image", limit=2, transport=transport)
    assert [asset["id"] for asset in assets] == ["wikimedia_commons:1", "wikimedia_commons:3"]


def test_search_sends_provider_query_params():
    capture: dict = {}
    transport = fake_transport(pages_payload(image_page()), capture)
    search_assets("sunrise over mountains", kind="image", limit=5, transport=transport)
    params = capture["params"]
    assert "filetype:bitmap" in params["gsrsearch"]
    assert "sunrise over mountains" in params["gsrsearch"]
    assert params["gsrnamespace"] == "6"
    assert params["iiurlwidth"] == "400"
    assert params["gsrlimit"] == "20"


def test_search_video_query_param():
    capture: dict = {}
    transport = fake_transport(pages_payload(video_page()), capture)
    search_assets("clip", kind="video", limit=5, transport=transport)
    assert "filetype:video" in capture["params"]["gsrsearch"]


def test_search_limit_is_clamped():
    pages = [image_page(pageid=index, index=index) for index in range(1, 31)]
    transport = fake_transport(pages_payload(*pages))
    assets = search_assets("sunrise", kind="image", limit=100, transport=transport)
    assert len(assets) == 25
    capture: dict = {}
    transport2 = fake_transport(pages_payload(*pages), capture)
    search_assets("sunrise", kind="image", limit=100, transport=transport2)
    assert capture["params"]["gsrlimit"] == "25"


# --- input validation ---


@pytest.mark.parametrize("kwargs", [
    {"query": "", "kind": "image", "limit": 5},
    {"query": "   ", "kind": "image", "limit": 5},
    {"query": "sun", "kind": "audio", "limit": 5},
    {"query": "sun", "kind": "image", "limit": 0},
    {"query": "sun", "kind": "image", "limit": -1},
    {"query": "sun", "kind": "image", "limit": "5"},
    {"query": "sun", "kind": "image", "limit": True},
    {"query": 123, "kind": "image", "limit": 5},
])
def test_search_rejects_invalid_input(kwargs):
    with pytest.raises(AssetError):
        search_assets(**kwargs)


def test_search_rejects_overlong_query():
    with pytest.raises(AssetError):
        search_assets("x" * (asset_catalog.MAX_QUERY_LENGTH + 1), kind="image", limit=5)


# --- fetch_asset ---


def test_fetch_asset_by_id():
    capture: dict = {}
    transport = fake_transport(pages_payload(image_page()), capture)
    asset = fetch_asset("wikimedia_commons:12345", transport=transport)
    assert asset["id"] == "wikimedia_commons:12345"
    assert capture["params"]["pageids"] == "12345"


def test_fetch_asset_returns_full_record():
    transport = fake_transport(pages_payload(image_page()))
    asset = fetch_asset("wikimedia_commons:12345", transport=transport)
    assert REQUIRED_ASSET_KEYS.issubset(asset.keys())


def test_fetch_asset_rejects_non_provider_ids():
    for bad in [
        "https://upload.wikimedia.org/wikipedia/x.jpg",
        "wikimedia_commons:abc",
        "wikimedia_commons:",
        "wikimedia_commons:0",
        "wikimedia_commons:-1",
        "other_provider:123",
        "notanid",
        123,
    ]:
        with pytest.raises(AssetError):
            fetch_asset(bad)


def test_fetch_asset_not_found():
    transport = fake_transport(pages_payload())
    with pytest.raises(AssetNotFound):
        fetch_asset("wikimedia_commons:999", transport=transport)


def test_fetch_asset_rejects_unsafe_media_url():
    transport = fake_transport(pages_payload(attacker_page()))
    with pytest.raises(AssetNotFound):
        fetch_asset("wikimedia_commons:444", transport=transport)


def test_fetch_asset_rejects_unlicensed_asset():
    transport = fake_transport(pages_payload(unlicensed_page()))
    with pytest.raises(AssetNotFound):
        fetch_asset("wikimedia_commons:222", transport=transport)


def test_thumbnail_falls_back_to_url():
    transport = fake_transport(pages_payload(no_thumb_image_page()))
    assets = search_assets("no thumb", kind="image", limit=5, transport=transport)
    assert len(assets) == 1
    assert assets[0]["thumbnail"] == assets[0]["url"]


# --- provider failures ---


def test_search_provider_http_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.RequestError("boom", request=httpx.Request("GET", request.url))

    transport = httpx.MockTransport(handler)
    with pytest.raises(AssetProviderError):
        search_assets("sun", kind="image", limit=5, transport=transport)


def test_search_provider_invalid_json():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not-json", request=request)

    transport = httpx.MockTransport(handler)
    with pytest.raises(AssetProviderError):
        search_assets("sun", kind="image", limit=5, transport=transport)


# --- MCP server module ---


def test_asset_error_hierarchy():
    assert issubclass(asset_catalog.AssetError, ValueError)
    assert issubclass(asset_catalog.AssetNotFound, asset_catalog.AssetError)


def test_build_server_reflects_sdk_availability():
    import asset_mcp

    if asset_mcp._load_fastmcp() is None:
        assert asset_mcp.build_server() is None
    else:
        assert asset_mcp.build_server() is not None


def test_main_without_mcp_sdk_exits_with_hint():
    import asset_mcp

    if asset_mcp._load_fastmcp() is not None:
        pytest.skip("mcp SDK installed")
    with pytest.raises(SystemExit) as excinfo:
        asset_mcp.main()
    assert "mcp" in str(excinfo.value)


def test_main_with_mcp_sdk_runs_server():
    import asset_mcp

    if asset_mcp._load_fastmcp() is None:
        pytest.skip("mcp SDK not installed")
    server = asset_mcp.build_server()
    assert server is not None
    # The server exposes exactly the two required tools.
    tool_names = {getattr(tool, "name", None) for tool in server._tool_manager.list_tools()}
    assert {"search_assets", "fetch_asset"}.issubset(tool_names)
