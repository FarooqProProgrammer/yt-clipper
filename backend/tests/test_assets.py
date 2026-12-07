"""Offline tests for asset catalog core and HTTP surface."""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from asset_catalog import AssetError, AssetNotFound, fetch_asset, search_assets


def _page(pageid: int, title: str, mime: str, license_short: str = "CC BY-SA 4.0", url: str | None = None) -> dict:
    media_url = url or f"https://upload.wikimedia.org/wikipedia/commons/{pageid}.jpg"
    return {
        "pageid": pageid,
        "title": title,
        "index": pageid,
        "imageinfo": [{
            "url": media_url,
            "thumburl": media_url,
            "mime": mime,
            "width": 800,
            "height": 600,
            "extmetadata": {
                "LicenseShortName": {"value": license_short},
                "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0/"},
                "Artist": {"value": "Alice Photographer"},
                "AttributionRequired": {"value": "true"},
            },
        }],
    }


class FakeTransport(httpx.BaseTransport):
    def __init__(self, payload: dict):
        self.payload = payload

    def handle_request(self, request: httpx.Request) -> httpx.Response:  # type: ignore[override]
        return httpx.Response(200, json=self.payload, request=request)


def test_search_assets_returns_licensed_raster_images_only() -> None:
    payload = {
        "query": {
            "pages": [
                _page(11, "File:Sky.jpg", "image/jpeg"),
                _page(12, "File:Logo.svg", "image/svg+xml"),
                _page(13, "File:Secret.jpg", "image/jpeg", license_short="All rights reserved"),
            ]
        }
    }
    results = search_assets("sky", kind="image", limit=5, transport=FakeTransport(payload))
    assert len(results) == 1
    assert results[0]["id"] == "wikimedia_commons:11"
    assert results[0]["license"] == "CC BY-SA 4.0"
    assert results[0]["attribution"] == "Alice Photographer"


def test_fetch_asset_rejects_arbitrary_urls_and_unknown_ids() -> None:
    with pytest.raises(AssetError):
        fetch_asset("https://evil.example/a.jpg")
    payload = {"query": {"pages": []}}
    with pytest.raises(AssetNotFound):
        fetch_asset("wikimedia_commons:999", transport=FakeTransport(payload))


def test_assets_http_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    from main import app

    sample = [{
        "id": "wikimedia_commons:11",
        "title": "File:Sky.jpg",
        "url": "https://upload.wikimedia.org/wikipedia/commons/11.jpg",
        "thumbnail": "https://upload.wikimedia.org/wikipedia/commons/11.jpg",
        "mime": "image/jpeg",
        "kind": "image",
        "license": "CC BY-SA 4.0",
        "licenseUrl": "https://creativecommons.org/licenses/by-sa/4.0/",
        "attribution": "Alice Photographer",
        "attributionRequired": True,
        "sourcePage": "https://commons.wikimedia.org/wiki/File:Sky.jpg",
        "provider": "wikimedia_commons",
        "width": 800,
        "height": 600,
    }]

    monkeypatch.setattr("main.search_assets", lambda query, kind="image", limit=10: sample)
    monkeypatch.setattr("main.fetch_asset", lambda asset_id: sample[0])

    client = TestClient(app)
    listed = client.get("/api/assets/search", params={"q": "sky", "kind": "image", "limit": 5})
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == "wikimedia_commons:11"

    detail = client.get("/api/assets/wikimedia_commons:11")
    assert detail.status_code == 200
    assert detail.json()["title"] == "File:Sky.jpg"
