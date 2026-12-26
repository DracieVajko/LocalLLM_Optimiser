"""Remote-mode token guard and host-exposure check."""

import pytest
from fastapi.testclient import TestClient

from lm_optimizer import web_main
from lm_optimizer.api.main import app
from lm_optimizer.config import config


def test_non_loopback_without_opt_in_is_refused(monkeypatch):
    monkeypatch.setattr(config.web_ui, "host", "0.0.0.0")
    monkeypatch.delenv("LM_OPTIMIZER_ALLOW_REMOTE", raising=False)

    with pytest.raises(SystemExit):
        web_main._check_host_exposure()


def test_remote_opt_in_without_token_is_refused(monkeypatch):
    monkeypatch.setattr(config.web_ui, "host", "0.0.0.0")
    monkeypatch.setenv("LM_OPTIMIZER_ALLOW_REMOTE", "1")
    monkeypatch.delenv("LM_OPTIMIZER_API_TOKEN", raising=False)

    with pytest.raises(SystemExit):
        web_main._check_host_exposure()


def test_remote_opt_in_with_token_is_allowed(monkeypatch):
    monkeypatch.setattr(config.web_ui, "host", "0.0.0.0")
    monkeypatch.setenv("LM_OPTIMIZER_ALLOW_REMOTE", "1")
    monkeypatch.setenv("LM_OPTIMIZER_API_TOKEN", "secret")

    web_main._check_host_exposure()  # must not raise


def test_mutating_request_requires_token(monkeypatch):
    monkeypatch.setenv("LM_OPTIMIZER_API_TOKEN", "secret")

    with TestClient(app, raise_server_exceptions=False) as client:
        missing = client.post("/api/optimize", json={"model_id": "m"})
        assert missing.status_code == 401

        present = client.post(
            "/api/optimize",
            json={"model_id": "m"},
            headers={"X-API-Token": "secret"},
        )
        assert present.status_code != 401


def test_foreign_host_header_is_refused_on_loopback_bind():
    """DNS rebinding: a non-loopback Host must not reach the loopback server."""
    with TestClient(app, raise_server_exceptions=False) as client:
        evil = client.get("/api/version", headers={"Host": "evil.example.com"})
        assert evil.status_code == 400
        assert "Host" in evil.json()["detail"]

        local = client.get("/api/version", headers={"Host": "127.0.0.1:8080"})
        assert local.status_code == 200
        named = client.get("/api/version", headers={"Host": "localhost:8080"})
        assert named.status_code == 200


def test_foreign_host_header_allowed_when_bound_remotely(monkeypatch):
    """Remote mode (opt-in + token) deliberately accepts other hostnames."""
    monkeypatch.setattr(config.web_ui, "host", "0.0.0.0")
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/version", headers={"Host": "lab.example.com"})
        assert response.status_code == 200


def test_cross_origin_mutation_is_refused():
    """A visited web page can send simple POSTs to loopback: refuse them.

    CORS only hides the response - it does not stop the side effect - so the
    server itself must reject a non-loopback Origin on mutating requests.
    """
    with TestClient(app, raise_server_exceptions=False) as client:
        evil = client.post(
            "/api/connect?url=http://127.0.0.1:1234",
            headers={"Origin": "https://evil.example.com"},
        )
        assert evil.status_code == 403

        local = client.post(
            "/api/connect?url=http://127.0.0.1:1234",
            headers={"Origin": "http://127.0.0.1:8080", "Host": "127.0.0.1:8080"},
        )
        assert local.status_code != 403

        # Another program on this computer is a different origin.
        neighbour = client.post(
            "/api/connect?url=http://127.0.0.1:1234",
            headers={"Origin": "http://127.0.0.1:9999", "Host": "127.0.0.1:8080"},
        )
        assert neighbour.status_code == 403


def test_cross_site_reads_of_the_api_are_refused():
    with TestClient(app, raise_server_exceptions=False) as client:
        evil = client.get("/api/version", headers={"Sec-Fetch-Site": "cross-site"})
        assert evil.status_code == 403
        own = client.get("/api/version", headers={"Sec-Fetch-Site": "same-origin"})
        assert own.status_code == 200


def test_remote_reads_need_the_token(monkeypatch):
    monkeypatch.setenv("LM_OPTIMIZER_API_TOKEN", "secret")
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/api/version").status_code == 401
        allowed = client.get("/api/version", headers={"X-API-Token": "secret"})
        assert allowed.status_code == 200


def test_duel_delete_rejects_a_traversing_id(monkeypatch, tmp_path):
    """The id becomes a directory name: rmtree must never leave the root."""
    from lm_optimizer.services import sandbox as _sb

    root = tmp_path / "sandbox"
    root.mkdir()
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "keep.txt").write_text("keep", encoding="utf-8")
    monkeypatch.setattr(_sb, "DEFAULT_SANDBOX_ROOT", root)

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.delete("/api/duels/..%5Cvictim")

    assert response.status_code == 400
    assert (victim / "keep.txt").exists()


def test_duel_html_is_served_in_an_opaque_origin(monkeypatch, tmp_path):
    """Model-written HTML must carry the sandbox CSP, not run same-origin."""
    from lm_optimizer.services import sandbox as _sb

    monkeypatch.setattr(_sb, "DEFAULT_SANDBOX_ROOT", tmp_path)
    side = tmp_path / "job1" / "A"
    side.mkdir(parents=True)
    (side / "index.html").write_text(
        "<html><script>fetch('/api/settings')</script></html>", encoding="utf-8"
    )

    with TestClient(app) as client:
        response = client.get("/sandbox/files/job1/A/index.html")

    assert response.status_code == 200
    csp = response.headers.get("content-security-policy", "")
    assert "sandbox" in csp and "allow-same-origin" not in csp
