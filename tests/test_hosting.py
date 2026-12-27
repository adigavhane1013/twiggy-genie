import argparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.genie.evaluate import base_url
from app.serve import hosting_port
from app.web_app import mount_web


def test_web_routes_and_api_remain_distinct(tmp_path):
    app = FastAPI()

    @app.get("/api/profile")
    def profile():
        return {"api": True}

    @app.post("/mcp")
    def mcp():
        return {"mcp": True}

    assert not mount_web(app, tmp_path)
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<title>Genie</title>")
    (tmp_path / "assets" / "index-test.js").write_text("const x = 1;")
    (tmp_path / "food.webp").write_bytes(b"fake-image")
    (tmp_path / ".env").write_text("must not serve")
    assert mount_web(app, tmp_path)
    with TestClient(app) as client:
        root = client.get("/")
        assert root.status_code == 200 and "Genie" in root.text
        assert root.headers["cache-control"] == "no-cache"
        assert client.get("/assets/index-test.js").text == "const x = 1;"
        assert client.get("/food.webp").headers["content-type"] == "image/webp"
        assert client.get("/missing.webp").status_code == 404
        assert client.get("/.env").status_code == 404
        assert client.get("/api/profile").json() == {"api": True}
        assert client.post("/mcp").json() == {"mcp": True}
        assert client.get("/api/unknown").status_code == 404
        assert client.get("/mcp").status_code == 405


def test_hosting_port_default_and_assigned():
    env = {}
    assert hosting_port(env) == 10000
    assert env["TWIGGY_MCP_URL"] == "http://127.0.0.1:10000/mcp"
    env = {"PORT": "8765"}
    assert hosting_port(env) == 8765
    assert env["TWIGGY_MCP_URL"] == "http://127.0.0.1:8765/mcp"


def test_hosting_port_keeps_explicit_mcp_url():
    env = {"PORT": "8765", "TWIGGY_MCP_URL": "https://example.test/mcp"}
    assert hosting_port(env) == 8765
    assert env["TWIGGY_MCP_URL"] == "https://example.test/mcp"


@pytest.mark.parametrize("port", ["", "0", "65536", "invalid"])
def test_invalid_port(port):
    with pytest.raises(ValueError, match="PORT"):
        hosting_port({"PORT": port})


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8000", "http://localhost:8000/", "https://example.test/",
])
def test_eval_origin_accepts_local_and_https(url):
    assert base_url(url) == url.rstrip("/")


@pytest.mark.parametrize("url", [
    "http://example.test", "https://user:pw@example.test", "https://example.test/path",
    "https://example.test/?key=secret", "https://example.test/#fragment", "file:///tmp/foo",
])
def test_eval_origin_rejects_unsafe_or_nonroot_urls(url):
    with pytest.raises(argparse.ArgumentTypeError):
        base_url(url)
