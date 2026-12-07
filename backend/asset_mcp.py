"""Clipcraft MCP server for licensed asset discovery.

Runtime needs the ``mcp`` package (FastMCP). ``asset_catalog`` contains the
core, offline-testable logic and is imported here regardless, so the server
module itself loads without the SDK.

Usage (stdio MCP server):

    python backend/asset_mcp.py

If the ``mcp`` package is missing, ``build_server()`` returns ``None`` and
``main()`` explains how to install it.
"""

from __future__ import annotations

from typing import Any

from asset_catalog import (
    AssetError,
    AssetNotFound,
    AssetProviderError,
    DEFAULT_LIMIT,
    fetch_asset as _fetch_asset,
    search_assets as _search_assets,
)

SEARCH_TOOL_DESCRIPTION = (
    "Search Wikimedia Commons for openly licensed raster images or videos. "
    "Returns title, URL, thumbnail, MIME, license, attribution and source page "
    "for each result, plus a provider-scoped asset id. Only raster image/video "
    "content under a recognized free license is returned."
)
FETCH_TOOL_DESCRIPTION = (
    "Resolve a single asset by its provider-scoped id (wikimedia_commons:<page id>). "
    "The id is looked up via the media provider only; arbitrary URLs are never accepted or fetched."
)


def _load_fastmcp() -> type | None:
    """Return FastMCP (mcp 1.x) or MCPServer (mcp 2.x), else standalone fastmcp."""
    try:
        from mcp.server.fastmcp import FastMCP  # type: ignore

        return FastMCP
    except Exception:  # pragma: no cover - depends on installed SDK
        pass
    try:
        from mcp.server.mcpserver import MCPServer  # type: ignore

        return MCPServer
    except Exception:  # pragma: no cover - depends on installed SDK
        pass
    try:
        from fastmcp import FastMCP  # type: ignore

        return FastMCP
    except Exception:  # pragma: no cover - depends on installed SDK
        return None


def build_server():
    """Build a FastMCP server with the search_assets and fetch_asset tools.

    Returns ``None`` when the ``mcp`` SDK (or ``fastmcp``) is not installed.
    """
    fastmcp_cls = _load_fastmcp()
    if fastmcp_cls is None:
        return None
    server = fastmcp_cls("clipcraft-assets")

    @server.tool()
    def search_assets(
        query: str,
        kind: str = "image",
        limit: int = DEFAULT_LIMIT,
    ) -> list[dict[str, Any]]:
        """Search Wikimedia Commons for openly licensed raster images or videos."""
        try:
            return _search_assets(query, kind=kind, limit=limit)
        except (AssetError, AssetNotFound, AssetProviderError) as exc:
            raise ValueError(str(exc)) from exc

    @server.tool()
    def fetch_asset(asset_id: str) -> dict[str, Any]:
        """Resolve a single asset by its provider-scoped id."""
        try:
            return _fetch_asset(asset_id)
        except (AssetError, AssetNotFound, AssetProviderError) as exc:
            raise ValueError(str(exc)) from exc

    return server


def main() -> None:
    server = build_server()
    if server is None:
        raise SystemExit(
            "The 'mcp' package is required to run the asset MCP server. "
            "Install with: pip install 'mcp>=1.2,<2' (FastMCP) or pip install 'mcp>=2' (MCPServer). "
            "On Windows, pywin32 is required for stdio transport."
        )
    server.run()


if __name__ == "__main__":
    main()
