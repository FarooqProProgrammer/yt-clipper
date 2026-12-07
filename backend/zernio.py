"""Zernio API v2 client: profiles, account connections, media uploads and posts.

The API key is only ever placed in the Authorization header of Zernio API calls. Errors are built from
the response body alone, so the key cannot leak through an exception string.
"""

import os
import uuid
from pathlib import Path
from typing import Any, Iterator

import httpx

DEFAULT_BASE_URL = "https://api.zernio.com/v2"
JSON_TIMEOUT = 30.0
UPLOAD_TIMEOUT = 600.0
PAGE_LIMIT = 100
UPLOAD_CHUNK = 1024 * 1024


def zernio_base_url() -> str:
    return (os.getenv("ZERNIO_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")


class ZernioError(Exception):
    def __init__(self, status: int, code: str, message: str, retryable: bool = False,
                 request_id: str | None = None):
        super().__init__(f"{code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.retryable = retryable
        self.request_id = request_id

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"

    def __repr__(self) -> str:
        return (f"ZernioError(status={self.status!r}, code={self.code!r}, message={self.message!r}, "
                f"retryable={self.retryable!r}, request_id={self.request_id!r})")


def _network_error() -> ZernioError:
    return ZernioError(status=0, code="network_error", message="Could not reach Zernio", retryable=True)


def _error_from_response(response: httpx.Response) -> ZernioError:
    status = response.status_code
    try:
        payload = response.json()
    except ValueError:
        payload = None
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict) and isinstance(error.get("code"), str):
        request_id = error.get("requestId")
        return ZernioError(
            status=status,
            code=error["code"],
            message=str(error.get("message") or f"Zernio answered HTTP {status}"),
            retryable=bool(error.get("retryable", False)),
            request_id=request_id if isinstance(request_id, str) else None,
        )
    return ZernioError(status=status, code=f"http_{status}", message=f"Zernio answered HTTP {status}",
                       retryable=status == 429 or status >= 500)


def _file_chunks(path: Path) -> Iterator[bytes]:
    with path.open("rb") as handle:
        while chunk := handle.read(UPLOAD_CHUNK):
            yield chunk


class ZernioClient:
    def __init__(self, api_key: str, base_url: str | None = None,
                 transport: httpx.BaseTransport | None = None):
        self._api_key = api_key
        self.base_url = (base_url or zernio_base_url()).rstrip("/")
        # No default auth header: the presigned media PUT goes to storage and must not carry the key.
        self._http = httpx.Client(transport=transport, timeout=JSON_TIMEOUT)

    def __repr__(self) -> str:
        return f"ZernioClient(base_url={self.base_url!r})"

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "ZernioClient":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # -- transport ---------------------------------------------------------------------------------

    def _send(self, method: str, url: str, **kwargs) -> httpx.Response:
        try:
            response = self._http.request(method, url, **kwargs)
        except httpx.HTTPError:
            raise _network_error() from None
        if response.is_error:
            raise _error_from_response(response)
        return response

    def _request(self, method: str, path: str, *, json: Any = None, params: dict | None = None,
                 idempotency_key: str | None = None) -> Any:
        headers = {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"}
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key
        response = self._send(method, f"{self.base_url}{path}", json=json, params=params, headers=headers)
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            raise ZernioError(status=response.status_code, code="invalid_response",
                              message="Zernio answered with a body that is not JSON") from None

    def _list(self, path: str, params: dict | None = None) -> list[dict]:
        items: list[dict] = []
        query = {"limit": PAGE_LIMIT, **(params or {})}
        while True:
            page = self._request("GET", path, params=query) or {}
            items.extend(page.get("data") or [])
            pagination = page.get("pagination") or {}
            cursor = pagination.get("nextCursor")
            if not pagination.get("hasMore") or not cursor:
                return items
            query = {**query, "cursor": cursor}

    # -- profiles ----------------------------------------------------------------------------------

    def list_profiles(self) -> list[dict]:
        return self._list("/profiles")

    def create_profile(self, name: str, idempotency_key: str | None = None) -> dict:
        # Zernio requires an Idempotency-Key on POST /profiles.
        return self._request("POST", "/profiles", json={"name": name},
                             idempotency_key=idempotency_key or str(uuid.uuid4()))

    # -- connections -------------------------------------------------------------------------------

    def create_connection(self, platform: str, profile_id: str, redirect_url: str) -> dict:
        return self._request("POST", "/connections",
                             json={"platform": platform, "profileId": profile_id, "redirectUrl": redirect_url})

    def get_connection(self, connection_id: str) -> dict:
        return self._request("GET", f"/connections/{connection_id}")

    def complete_connection(self, connection_id: str, option_ids: list[str]) -> dict:
        return self._request("POST", f"/connections/{connection_id}/complete",
                             json={"optionIds": list(option_ids)})

    # -- accounts ----------------------------------------------------------------------------------

    def list_accounts(self, profile_id: str) -> list[dict]:
        return self._list("/accounts", {"profileId": profile_id})

    def delete_account(self, account_id: str, idempotency_key: str | None = None) -> None:
        # Answers 202 with an account_disconnect job; Zernio requires an Idempotency-Key.
        self._request("DELETE", f"/accounts/{account_id}",
                      idempotency_key=idempotency_key or str(uuid.uuid4()))

    # -- media -------------------------------------------------------------------------------------

    def upload_media(self, path: Path, content_type: str = "video/mp4",
                     idempotency_key: str | None = None) -> str:
        path = Path(path)
        size = path.stat().st_size
        upload = self._request("POST", "/media/uploads",
                               json={"filename": path.name, "contentType": content_type, "size": size},
                               idempotency_key=idempotency_key or str(uuid.uuid4()))
        # Presigned storage URL: no Authorization header, same Content-Type, explicit length (no chunking).
        self._send("PUT", upload["uploadUrl"], content=_file_chunks(path),
                   headers={"Content-Type": content_type, "Content-Length": str(size)},
                   timeout=UPLOAD_TIMEOUT)
        completed = self._request("POST", f"/media/uploads/{upload['id']}/complete")
        return completed["url"]

    # -- posts -------------------------------------------------------------------------------------

    def create_post(self, body: dict, idempotency_key: str) -> dict:
        return self._request("POST", "/posts", json=body, idempotency_key=idempotency_key)

    def get_post(self, post_id: str) -> dict:
        return self._request("GET", f"/posts/{post_id}")
