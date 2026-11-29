"""Prism API routes: real request shapes, honest errors and saved outputs."""

from fastapi.testclient import TestClient
import httpx
import pytest

from lm_optimizer.api import prism_routes
from lm_optimizer.api.main import app


class FakeResponse:
    def __init__(self, payload=None, status_code=200, text=""):
        self._payload = payload
        self.status_code = status_code
        self._text = text

    def json(self):
        return self._payload

    @property
    def text(self):
        return self._text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                "bad status", request=httpx.Request("GET", "http://test"),
                response=httpx.Response(self.status_code, text=self._text),
            )


class FakeAsyncClient:
    get_result = FakeResponse({"status": "ok", "version": "unified-test"})
    post_result = None
    post_error = None

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, url, **kwargs):
        return self.get_result

    async def post(self, url, **kwargs):
        if self.post_error is not None:
            raise self.post_error
        return self.post_result or FakeResponse({})


def test_list_tests_reports_reachable(monkeypatch):
    monkeypatch.setattr(prism_routes.httpx, "AsyncClient", FakeAsyncClient)
    client = TestClient(app)
    response = client.get("/api/prism/tests")
    assert response.status_code == 200
    body = response.json()
    assert body["reachable"] is True
    assert body["version"] == "unified-test"
    assert len(body["tests"]) == 7
    assert {t["id"] for t in body["tests"]} >= {"ocr", "tts", "restore"}


def test_run_test_returns_honest_error_when_prism_is_down(monkeypatch):
    class DownClient(FakeAsyncClient):
        post_error = httpx.ConnectError("refused")

    monkeypatch.setattr(prism_routes.httpx, "AsyncClient", DownClient)
    monkeypatch.setattr(
        prism_routes.settings_repo,
        "get",
        lambda key, default=None: "http://127.0.0.1:1" if key == "prism_url" else default,
    )
    client = TestClient(app)
    response = client.post("/api/prism/tests/tts", json={})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["error"]
    assert "ConnectError" in body["error"]


def test_outputs_list_serve_and_reject_traversal(monkeypatch, tmp_path):
    (tmp_path / "sample.png").write_bytes(b"png-bytes")
    monkeypatch.setattr(prism_routes, "OUTPUT_DIR", tmp_path)

    client = TestClient(app)
    listed = client.get("/api/prism/outputs")
    assert listed.status_code == 200
    assert listed.json()["outputs"][0]["name"] == "sample.png"

    served = client.get("/api/prism/output/sample.png")
    assert served.status_code == 200
    assert served.content == b"png-bytes"

    bad = client.get("/api/prism/output/..%2Fsecret")
    # Either the router rejects the encoded separator or the path guard
    # rejects the traversal — both are safe outcomes.
    assert bad.status_code in (400, 404)
