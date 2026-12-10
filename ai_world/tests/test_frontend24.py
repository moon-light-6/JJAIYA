"""프론트 교체 가능성: 서버는 폴더 하나만 가리키고, 기본 화면은 /api/v1 계약만 쓴다."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server24.app as srv

STATIC = Path(srv.ROOT) / "server24" / "static"


def test_default_frontend_is_served_and_assets_resolve():
    c = TestClient(srv.app)
    r = c.get("/")
    assert r.status_code == 200 and "AI World v2.4" in r.text and 'name="aiworld-api" content="1"' in r.text
    for href in re.findall(r'(?:src|href)="(/static/[^"]+)"', r.text):
        assert c.get(href).status_code == 200, href


def test_frontend_uses_only_versioned_api_and_no_engine_internals():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'base: "/api/v1"' in js
    # 모든 서버 호출은 API 객체를 거친다(다른 곳에서 fetch 를 직접 부르지 않는다)
    outside = js.split("const COLORS")[0]
    assert js.count("fetch(") == outside.count("fetch(") == 2
    for forbidden in ("/api/start", "/api/status", "/ws", "truth.jsonl", "aiworld24"):
        assert forbidden not in js
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "<script>" not in html and "fetch(" not in html                 # HTML 에는 서버 호출 코드가 없다
    assert '<script src="/static/app.js">' in html


def test_every_api_endpoint_in_docs_exists_in_the_server():
    doc = (Path(srv.ROOT) / "server24" / "API.md").read_text(encoding="utf-8")
    routes = {(m, r.path) for r in srv.app.routes if hasattr(r, "methods") for m in r.methods}
    for method, path in re.findall(r"\| (GET|POST) \| `(/api/v1/[^`?]+)", doc):
        assert (method, path) in routes, (method, path)
    for method, path in routes:
        if path.startswith("/api/v1/"):
            assert path in doc, f"API.md 에 없는 엔드포인트: {path}"


def test_frontend_dir_can_be_swapped(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<h1>다른 프론트</h1>", encoding="utf-8")
    monkeypatch.setattr(srv, "FRONTEND", tmp_path)
    c = TestClient(srv.app)
    assert "다른 프론트" in c.get("/").text
    assert c.get("/api/v1/health").json()["ok"]                       # API 는 프론트와 무관하게 동작
    monkeypatch.setattr(srv, "FRONTEND", tmp_path / "없음")
    assert c.get("/").status_code == 404


@pytest.mark.skipif(shutil.which("node") is None, reason="node 없음")
def test_app_js_has_valid_syntax():
    r = subprocess.run(["node", "--check", str(STATIC / "app.js")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
