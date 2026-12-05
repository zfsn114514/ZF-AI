"""更新检查：只读 GitHub Releases，不依赖前端。"""
from __future__ import annotations

import io
import json

import pytest

from nexus_ai.services import update


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def _release(tag: str, *, setup: bool = True) -> dict:
    assets = []
    if setup:
        assets.append(
            {
                "name": "ZF AI_0.6.0_x64-setup.exe",
                "browser_download_url": "https://github.com/o/r/releases/download/v0.6.0/setup.exe",
            }
        )
    return {
        "tag_name": tag,
        "html_url": f"https://github.com/o/r/releases/tag/{tag}",
        "body": "修复了一些问题。",
        "published_at": "2026-12-01T10:00:00Z",
        "assets": assets,
    }


def test_version_key_compares_numerically():
    assert update._version_key("v0.10.0") > update._version_key("0.9.9")
    assert update._version_key("0.5.0-beta.1") == (0, 5, 0, 1)


def test_check_reports_new_release(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout=0):
        seen["url"] = request.full_url
        seen["timeout"] = timeout
        return _Response(json.dumps(_release("v0.6.0")).encode())

    monkeypatch.setattr(update.urllib.request, "urlopen", fake_urlopen)
    result = update.check_for_update("0.5.0", repo="o/r", timeout=3)

    assert seen["url"] == "https://api.github.com/repos/o/r/releases/latest"
    assert seen["timeout"] == 3
    assert result["latest"] == "0.6.0"
    assert result["has_update"] is True
    assert result["download_url"].endswith("setup.exe")
    assert result["error"] == ""


def test_check_reports_current_is_latest(monkeypatch):
    monkeypatch.setattr(
        update.urllib.request,
        "urlopen",
        lambda request, timeout=0: _Response(json.dumps(_release("v0.5.0")).encode()),
    )
    result = update.check_for_update("0.5.0", repo="o/r")
    assert result["has_update"] is False
    assert result["latest"] == "0.5.0"


def test_check_handles_missing_release(monkeypatch):
    import urllib.error

    def fake_urlopen(request, timeout=0):
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)

    monkeypatch.setattr(update.urllib.request, "urlopen", fake_urlopen)
    result = update.check_for_update("0.5.0", repo="o/r")
    assert result["has_update"] is False
    assert "还没有发布 Release" in result["error"]


def test_open_rejects_non_github_url():
    with pytest.raises(ValueError):
        update.open_external_url("https://example.com/setup.exe")
    with pytest.raises(ValueError):
        update.open_external_url("file:///C:/setup.exe")


class _HtmlResponse(_Response):
    """发布页兜底走的是带 geturl() 的响应。"""

    def __init__(self, body: bytes, final_url: str) -> None:
        super().__init__(body)
        self._final_url = final_url

    def geturl(self) -> str:
        return self._final_url


def test_api_rate_limit_falls_back_to_release_page(monkeypatch):
    import urllib.error

    calls: list[str] = []

    def fake_urlopen(request, timeout=0):
        calls.append(request.full_url)
        if "api.github.com" in request.full_url:
            raise urllib.error.HTTPError(request.full_url, 403, "rate limit exceeded", {}, None)
        return _HtmlResponse(
            b"<html></html>",
            "https://github.com/o/r/releases/tag/v0.7.0",
        )

    monkeypatch.setattr(update.urllib.request, "urlopen", fake_urlopen)
    result = update.check_for_update("0.5.0", repo="o/r", timeout=3)

    assert calls[1] == "https://github.com/o/r/releases/latest"
    assert result["latest"] == "0.7.0"
    assert result["has_update"] is True
    assert result["source"] == "releases_page"
    assert result["error"] == ""
    assert result["download_url"] == "https://github.com/o/r/releases/tag/v0.7.0"


def test_rate_limit_without_release_page_still_explains(monkeypatch):
    import urllib.error

    def fake_urlopen(request, timeout=0):
        raise urllib.error.HTTPError(request.full_url, 403, "rate limit exceeded", {}, None)

    monkeypatch.setattr(update.urllib.request, "urlopen", fake_urlopen)
    result = update.check_for_update("0.5.0", repo="o/r")
    assert result["has_update"] is False
    assert "限流" in result["error"]
    assert "发布页也没取到" in result["error"]
