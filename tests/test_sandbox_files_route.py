"""Artifact previews must serve both sandbox and bakeoff workdirs, safely."""

from __future__ import annotations

from fastapi.testclient import TestClient

from lm_optimizer.api.main import app


def test_serves_a_sandbox_artifact(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "results" / "sandbox" / "company_website" / "run1" / "index.html"
    target.parent.mkdir(parents=True)
    target.write_text("<h1>sandbox</h1>", encoding="utf-8")
    response = TestClient(app).get(
        "/api/sandbox/files", params={"file_path": "company_website/run1/index.html"}
    )
    assert response.status_code == 200, response.text
    assert "sandbox" in response.text


def test_serves_a_bakeoff_artifact(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = (
        tmp_path / "results" / "bakeoff" / "model" / "company_website" / "stamp" / "index.html"
    )
    target.parent.mkdir(parents=True)
    target.write_text("<h1>bakeoff</h1>", encoding="utf-8")
    response = TestClient(app).get(
        "/api/sandbox/files",
        params={"file_path": "model/company_website/stamp/index.html"},
    )
    assert response.status_code == 200, response.text
    assert "bakeoff" in response.text


def test_rejects_traversal(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "results" / "sandbox").mkdir(parents=True)
    (tmp_path / "results" / "secret.txt").write_text("secret", encoding="utf-8")
    response = TestClient(app).get(
        "/api/sandbox/files", params={"file_path": "../secret.txt"}
    )
    assert response.status_code == 403


def test_json_artifact_is_served_as_formatted_html(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "results" / "sandbox" / "task" / "run" / "stats.json"
    target.parent.mkdir(parents=True)
    target.write_text('{"meshes": 64, "ok": true}', encoding="utf-8")
    response = TestClient(app).get(
        "/api/sandbox/files", params={"file_path": "task/run/stats.json"}
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/html")
    assert '<div class="bar">' in response.text
    assert "&quot;meshes&quot;" in response.text  # escaped, safe to embed
    assert "\n  " in response.text  # pretty-printed JSON, not one long line


def test_text_artifact_gets_the_viewer_chrome(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "results" / "sandbox" / "task" / "run" / "build_scene.py"
    target.parent.mkdir(parents=True)
    target.write_text("import bpy\nprint('hi')", encoding="utf-8")
    response = TestClient(app).get(
        "/api/sandbox/files", params={"file_path": "task/run/build_scene.py"}
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/html")
    assert "build_scene.py" in response.text
    assert "<pre>" in response.text
    assert "import bpy" in response.text


def test_invalid_json_is_labeled_not_prettified(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "results" / "sandbox" / "task" / "run" / "broken.json"
    target.parent.mkdir(parents=True)
    target.write_text("{not json", encoding="utf-8")
    response = TestClient(app).get(
        "/api/sandbox/files", params={"file_path": "task/run/broken.json"}
    )
    assert response.status_code == 200
    assert "invalid JSON" in response.text


def test_html_artifact_stays_raw(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "results" / "sandbox" / "task" / "run" / "index.html"
    target.parent.mkdir(parents=True)
    target.write_text("<h1>scene</h1>", encoding="utf-8")
    response = TestClient(app).get(
        "/api/sandbox/files", params={"file_path": "task/run/index.html"}
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "connect-src 'none'" in response.headers["content-security-policy"]
    assert '<div class="bar">' not in response.text  # the browser renders it


def test_raw_query_returns_plain_text(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "results" / "sandbox" / "task" / "run" / "thinking.log"
    target.parent.mkdir(parents=True)
    target.write_text("Let me think...", encoding="utf-8")
    response = TestClient(app).get(
        "/api/sandbox/files",
        params={"file_path": "task/run/thinking.log", "raw": "true"},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == "Let me think..."


def test_image_artifact_is_served_as_png_bytes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "results" / "sandbox" / "vision" / "run" / "frames" / "frame_0001.png"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"\x89PNG\r\n\x1a\nFAKE")
    response = TestClient(app).get(
        "/api/sandbox/image", params={"file_path": "vision/run/frames/frame_0001.png"}
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/png")
    assert response.content == b"\x89PNG\r\n\x1a\nFAKE"


def test_image_endpoint_rejects_non_images(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "results" / "sandbox" / "task" / "run" / "secret.txt"
    target.parent.mkdir(parents=True)
    target.write_text("secret", encoding="utf-8")
    response = TestClient(app).get(
        "/api/sandbox/image", params={"file_path": "task/run/secret.txt"}
    )
    assert response.status_code == 404


def test_image_endpoint_rejects_traversal(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "results" / "sandbox").mkdir(parents=True)
    response = TestClient(app).get(
        "/api/sandbox/image", params={"file_path": "../secret.png"}
    )
    assert response.status_code == 403


def _ascii_stl(triangles) -> str:
    lines = ["solid part"]
    for tri in triangles:
        lines += ["  facet normal 0 0 0", "    outer loop"]
        lines += [f"      vertex {x} {y} {z}" for x, y, z in tri]
        lines += ["    endloop", "  endfacet"]
    lines.append("endsolid part")
    return "\n".join(lines)


_TETRAHEDRON = [
    [(0, 0, 0), (0, 10, 0), (10, 0, 0)],
    [(0, 0, 0), (10, 0, 0), (0, 0, 10)],
    [(0, 0, 0), (0, 0, 10), (0, 10, 0)],
    [(10, 0, 0), (0, 10, 0), (0, 0, 10)],
]


def test_stl_artifact_is_served_as_a_3d_html_preview(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "results" / "sandbox" / "cad" / "run" / "part.stl"
    target.parent.mkdir(parents=True)
    target.write_text(_ascii_stl(_TETRAHEDRON), encoding="utf-8")

    response = TestClient(app).get(
        "/api/sandbox/files", params={"file_path": "cad/run/part.stl"}
    )

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/html")
    # An SVG of the real triangles, not the raw STL text.
    assert response.text.count("<polygon") == 4
    assert "watertight" in response.text
    assert "triangles <b>4</b>" in response.text
    assert "<pre>" not in response.text


def test_save_artifact_copies_to_a_chosen_folder(tmp_path, monkeypatch):
    """The UI can save an artifact somewhere specific (e.g. the Desktop)."""
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "results" / "sandbox" / "cad" / "run" / "part.stl"
    source.parent.mkdir(parents=True)
    source.write_text("solid x\nendsolid x\n", encoding="utf-8")
    target = tmp_path / "Desktop"
    target.mkdir()

    response = TestClient(app).post(
        "/api/sandbox/save-artifact",
        json={"file_path": "cad/run/part.stl", "target_dir": str(target)},
    )

    assert response.status_code == 200, response.text
    saved = response.json()["saved"]
    assert saved == str(target / "part.stl")
    assert (target / "part.stl").read_text(encoding="utf-8") == "solid x\nendsolid x\n"


def test_save_artifact_rejects_traversal_and_missing_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "results" / "sandbox").mkdir(parents=True)
    (tmp_path / "results" / "secret.txt").write_text("secret", encoding="utf-8")
    client = TestClient(app)

    traversal = client.post(
        "/api/sandbox/save-artifact",
        json={"file_path": "../secret.txt", "target_dir": str(tmp_path)},
    )
    assert traversal.status_code == 403

    source = tmp_path / "results" / "sandbox" / "task" / "run" / "index.html"
    source.parent.mkdir(parents=True)
    source.write_text("<h1>x</h1>", encoding="utf-8")
    missing = client.post(
        "/api/sandbox/save-artifact",
        json={"file_path": "task/run/index.html", "target_dir": str(tmp_path / "nope")},
    )
    assert missing.status_code == 400


def test_unreadable_stl_falls_back_to_the_text_viewer(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "results" / "sandbox" / "cad" / "run" / "broken.stl"
    target.parent.mkdir(parents=True)
    target.write_text("not an stl", encoding="utf-8")

    response = TestClient(app).get(
        "/api/sandbox/files", params={"file_path": "cad/run/broken.stl"}
    )

    assert response.status_code == 200
    assert "<pre>" in response.text
    assert "not an stl" in response.text
