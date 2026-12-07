import json

import httpx
import pytest

from zernio import ZernioClient, ZernioError

BASE = "https://zernio.test/v2"
KEY = "sk_test"


def make_client(handler):
    calls = []

    def record(request: httpx.Request) -> httpx.Response:
        request.read()
        calls.append(request)
        return handler(request)

    return ZernioClient(KEY, base_url=BASE, transport=httpx.MockTransport(record)), calls


def body(request: httpx.Request):
    return json.loads(request.content) if request.content else None


def test_sends_bearer_key_and_base_url():
    client, calls = make_client(lambda r: httpx.Response(
        200, json={"data": [{"id": "p1"}], "pagination": {"nextCursor": None, "hasMore": False}}))
    assert client.list_profiles() == [{"id": "p1"}]
    assert str(calls[0].url.copy_with(query=None)) == f"{BASE}/profiles"
    assert calls[0].method == "GET"
    assert calls[0].headers["Authorization"] == "Bearer sk_test"


def test_base_url_defaults_to_env(monkeypatch):
    monkeypatch.setenv("ZERNIO_BASE_URL", "https://env.zernio.test/v2/")
    calls = []
    transport = httpx.MockTransport(lambda r: (calls.append(r), httpx.Response(200, json={"data": []}))[1])
    client = ZernioClient(KEY, transport=transport)
    client.list_profiles()
    assert str(calls[0].url).startswith("https://env.zernio.test/v2/profiles")


def test_list_accounts_follows_cursor():
    pages = {
        None: {"data": [{"id": "a1"}, {"id": "a2"}], "pagination": {"nextCursor": "c2", "hasMore": True}},
        "c2": {"data": [{"id": "a3"}], "pagination": {"nextCursor": None, "hasMore": False}},
    }
    client, calls = make_client(lambda r: httpx.Response(200, json=pages[r.url.params.get("cursor")]))
    accounts = client.list_accounts("prof_1")
    assert [a["id"] for a in accounts] == ["a1", "a2", "a3"]
    assert len(calls) == 2
    assert calls[0].url.path == "/v2/accounts"
    assert calls[0].url.params["profileId"] == "prof_1"
    assert "cursor" not in calls[0].url.params
    assert calls[1].url.params["cursor"] == "c2"
    assert calls[1].url.params["profileId"] == "prof_1"


def test_upload_media_three_steps(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x" * 1234)

    def handler(request):
        if request.method == "POST" and request.url.path == "/v2/media/uploads":
            return httpx.Response(201, json={"id": "u1", "uploadUrl": "https://storage.test/put/u1?sig=abc",
                                             "url": "https://media.test/temp.mp4", "expiresIn": 3600})
        if request.method == "PUT":
            return httpx.Response(200)
        if request.url.path == "/v2/media/uploads/u1/complete":
            return httpx.Response(200, json={"id": "u1", "url": "https://media.test/final.mp4", "status": "completed"})
        return httpx.Response(404, json={"error": {"code": "not_found", "message": "?"}})

    client, calls = make_client(handler)
    assert client.upload_media(video) == "https://media.test/final.mp4"
    assert [(c.method, c.url.path) for c in calls] == [
        ("POST", "/v2/media/uploads"), ("PUT", "/put/u1"), ("POST", "/v2/media/uploads/u1/complete")]
    assert body(calls[0]) == {"filename": "clip.mp4", "contentType": "video/mp4", "size": 1234}
    assert calls[0].headers.get("Idempotency-Key")
    put = calls[1]
    assert str(put.url) == "https://storage.test/put/u1?sig=abc"
    assert "Authorization" not in put.headers
    assert put.headers["Content-Type"] == "video/mp4"
    assert put.headers["Content-Length"] == "1234"
    assert "Transfer-Encoding" not in put.headers  # presigned storage PUTs reject chunked bodies
    assert put.content == b"x" * 1234
    assert calls[2].headers["Authorization"] == "Bearer sk_test"


def test_create_post_sends_idempotency_key():
    client, calls = make_client(lambda r: httpx.Response(201, json={"id": "post_1", "status": "scheduled"}))
    post = client.create_post({"content": "hi"}, idempotency_key="job_1")
    assert post == {"id": "post_1", "status": "scheduled"}
    assert calls[0].method == "POST" and calls[0].url.path == "/v2/posts"
    assert calls[0].headers["Idempotency-Key"] == "job_1"
    assert body(calls[0]) == {"content": "hi"}


def test_connection_calls():
    def handler(request):
        if request.method == "POST" and request.url.path == "/v2/connections":
            return httpx.Response(201, json={"id": "c1", "status": "awaiting_authorization", "authUrl": "https://auth"})
        if request.url.path == "/v2/connections/c1/complete":
            return httpx.Response(200, json={"id": "c1", "status": "connected", "accountIds": ["a1"]})
        return httpx.Response(200, json={"id": "c1", "status": "awaiting_selection", "options": []})

    client, calls = make_client(handler)
    created = client.create_connection("tiktok", "prof_1", "http://localhost:5173/?social=return")
    assert created["authUrl"] == "https://auth"
    assert body(calls[0]) == {"platform": "tiktok", "profileId": "prof_1",
                              "redirectUrl": "http://localhost:5173/?social=return"}
    assert client.get_connection("c1")["status"] == "awaiting_selection"
    assert calls[1].method == "GET" and calls[1].url.path == "/v2/connections/c1"
    assert client.complete_connection("c1", ["o1", "o2"])["accountIds"] == ["a1"]
    assert body(calls[2]) == {"optionIds": ["o1", "o2"]}


def test_profile_account_and_post_calls():
    def handler(request):
        if request.method == "POST":
            return httpx.Response(201, json={"id": "prof_1", "name": "Clipcraft"})
        if request.method == "DELETE":
            return httpx.Response(202, json={"id": "job_9", "status": "queued", "type": "account_disconnect"})
        return httpx.Response(200, json={"id": "post_1", "status": "published"})

    client, calls = make_client(handler)
    assert client.create_profile("Clipcraft") == {"id": "prof_1", "name": "Clipcraft"}
    assert body(calls[0]) == {"name": "Clipcraft"}
    assert calls[0].headers.get("Idempotency-Key")
    assert client.delete_account("acc_1") is None
    assert calls[1].method == "DELETE" and calls[1].url.path == "/v2/accounts/acc_1"
    assert calls[1].headers.get("Idempotency-Key")
    assert client.get_post("post_1")["status"] == "published"
    assert calls[2].url.path == "/v2/posts/post_1"


def test_v2_error_body_becomes_zernio_error():
    client, _ = make_client(lambda r: httpx.Response(422, json={"error": {
        "code": "invalid_field_value", "message": "bad", "retryable": False, "requestId": "r1"}}))
    with pytest.raises(ZernioError) as info:
        client.create_post({}, idempotency_key="job_1")
    err = info.value
    assert (err.status, err.code, err.message, err.retryable, err.request_id) == (
        422, "invalid_field_value", "bad", False, "r1")
    assert str(err) == "invalid_field_value: bad"


def test_non_json_error_and_network_error():
    client, _ = make_client(lambda r: httpx.Response(502, text="<html>Bad gateway</html>"))
    with pytest.raises(ZernioError) as info:
        client.list_profiles()
    assert info.value.status == 502
    assert info.value.code == "http_502"
    assert info.value.retryable is True

    def boom(request):
        raise httpx.ConnectError("connection refused", request=request)

    client = ZernioClient(KEY, base_url=BASE, transport=httpx.MockTransport(boom))
    with pytest.raises(ZernioError) as info:
        client.get_post("p1")
    err = info.value
    assert (err.status, err.code, err.message, err.retryable) == (0, "network_error", "Could not reach Zernio", True)


def test_errors_never_include_api_key(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"1")

    def echo_key(request):
        # A hostile or buggy server echoing the request headers back must not matter: the key is the
        # client's input, never something the error string is built from except via the response body.
        return httpx.Response(401, json={"error": {"code": "unauthorized", "message": "Invalid API key",
                                                   "retryable": False, "requestId": None}})

    def leaky_network(request):
        raise httpx.ConnectError(f"failed with headers {dict(request.headers)}", request=request)

    cases = [
        lambda r: httpx.Response(422, json={"error": {"code": "x", "message": "bad", "retryable": False}}),
        lambda r: httpx.Response(502, text="oops"),
        lambda r: httpx.Response(500, json=["not", "an", "envelope"]),
        echo_key,
        leaky_network,
    ]
    for handler in cases:
        client = ZernioClient(KEY, base_url=BASE, transport=httpx.MockTransport(handler))
        for call in (client.list_profiles, lambda: client.upload_media(video),
                     lambda: client.create_post({}, idempotency_key="j")):
            with pytest.raises(ZernioError) as info:
                call()
            err = info.value
            assert KEY not in str(err)
            assert KEY not in repr(err)
            # No chained httpx exception (whose text may carry request details) travels with the error.
            assert err.__cause__ is None
            assert err.__context__ is None or err.__suppress_context__
