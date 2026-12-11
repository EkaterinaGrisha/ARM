"""The built interface: its page is checked on every visit, so an update reaches a browser that saw the old one."""

import importlib

from fastapi.testclient import TestClient


def test_the_page_of_the_interface_is_not_kept_by_the_browser(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text('<script src="/assets/index-1.js"></script>', encoding="utf-8")
    (dist / "assets" / "index-1.js").write_text("", encoding="utf-8")
    monkeypatch.setenv("ARM_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ARM_FRONTEND_DIST", str(dist))
    import arm_web.main

    with TestClient(importlib.reload(arm_web.main).app) as client:
        page = client.get("/jobs/abc")
        assert page.status_code == 200 and page.headers["cache-control"] == "no-cache"
        assert "cache-control" not in client.get("/assets/index-1.js").headers
