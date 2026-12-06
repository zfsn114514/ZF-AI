"""更新检查：只读 GitHub Releases，且只认桌面版（跳过安卓版发布）。"""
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


def _android_release(tag: str) -> dict:
    return {
        "tag_name": tag,
        "html_url": f"https://github.com/o/r/releases/tag/{tag}",
        "body": "安卓版。",
        "published_at": "2026-12-06T10:00:00Z",
        "assets": [
            {
                "name": "ZF-AI-3.1.1.apk",
                "browser_download_url": f"https://github.com/o/r/releases/download/{tag}/ZF-AI-3.1.1.apk",
            }
        ],
    }


def _json_response(releases: list[dict]) -> _Response:
    return _Response(json.dumps(releases).encode())


def test_version_key_compares_numerically():
    assert update._version_key("v0.10.0") > update._version_key("0.9.9")
    assert update._version_key("0.5.0-beta.1") == (0, 5, 0, 1)


def test_check_reports_new_release(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout=0):
        seen["url"] = request.full_url
        seen["timeout"] = timeout
        return _json_response([_release("v0.6.0")])

    monkeypatch.setattr(update.urllib.request, "urlopen", fake_urlopen)
    result = update.check_for_update("0.5.0", repo="o/r", timeout=3)

    assert seen["url"] == "https://api.github.com/repos/o/r/releases?per_page=30"
    assert seen["timeout"] == 3
    assert result["latest"] == "0.6.0"
    assert result["has_update"] is True
    assert result["download_url"].endswith("setup.exe")
    assert result["error"] == ""


def test_check_reports_current_is_latest(monkeypatch):
    monkeypatch.setattr(
        update.urllib.request,
        "urlopen",
        lambda request, timeout=0: _json_response([_release("v0.5.0")]),
    )
    result = update.check_for_update("0.5.0", repo="o/r")
    assert result["has_update"] is False
    assert result["latest"] == "0.5.0"


def test_android_release_is_ignored(monkeypatch):
    """安卓版版本号更高（3.1.1 > 0.5.3），但不能被桌面端当成新版本。"""
    releases = [_android_release("android-v3.1.1"), _release("v0.5.3")]
    monkeypatch.setattr(
        update.urllib.request,
        "urlopen",
        lambda request, timeout=0: _json_response(releases),
    )
    result = update.check_for_update("0.5.3", repo="o/r")
    assert result["latest"] == "0.5.3"
    assert result["has_update"] is False
    assert ".apk" not in result["download_url"]


def test_only_android_releases_reports_clean(monkeypatch):
    monkeypatch.setattr(
        update.urllib.request,
        "urlopen",
        lambda request, timeout=0: _json_response([_android_release("android-v3.1.1")]),
    )
    result = update.check_for_update("0.5.3", repo="o/r")
    assert result["has_update"] is False
    assert "安卓版" in result["error"]
    assert result["latest"] == ""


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


_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <link rel="alternate" type="text/html" href="https://github.com/o/r/releases/tag/android-v3.1.1"/>
    <title>ZF AI 安卓版 3.1.1</title>
  </entry>
  <entry>
    <link rel="alternate" type="text/html" href="https://github.com/o/r/releases/tag/v0.7.0"/>
    <title>ZF AI 0.7.0</title>
  </entry>
</feed>
"""

_ATOM_ANDROID_ONLY = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <link rel="alternate" type="text/html" href="https://github.com/o/r/releases/tag/android-v3.1.1"/>
    <title>ZF AI 安卓版 3.1.1</title>
  </entry>
</feed>
"""


def test_api_rate_limit_falls_back_to_atom(monkeypatch):
    import urllib.error

    calls: list[str] = []

    def fake_urlopen(request, timeout=0):
        calls.append(request.full_url)
        if "api.github.com" in request.full_url:
            raise urllib.error.HTTPError(request.full_url, 403, "rate limit exceeded", {}, None)
        return _Response(_ATOM.encode())

    monkeypatch.setattr(update.urllib.request, "urlopen", fake_urlopen)
    result = update.check_for_update("0.5.0", repo="o/r", timeout=3)

    assert calls[1] == "https://github.com/o/r/releases.atom"
    assert result["latest"] == "0.7.0"  # tag 取自链接，不是 Release 名称
    assert result["has_update"] is True
    assert result["source"] == "releases_page"
    assert result["error"] == ""
    assert result["download_url"] == "https://github.com/o/r/releases/tag/v0.7.0"


def test_rate_limit_atom_only_android_still_explains(monkeypatch):
    import urllib.error

    def fake_urlopen(request, timeout=0):
        if "api.github.com" in request.full_url:
            raise urllib.error.HTTPError(request.full_url, 403, "rate limit exceeded", {}, None)
        return _Response(_ATOM_ANDROID_ONLY.encode())

    monkeypatch.setattr(update.urllib.request, "urlopen", fake_urlopen)
    result = update.check_for_update("0.5.0", repo="o/r")
    assert result["has_update"] is False
    assert "限流" in result["error"]
    assert "发布页也没取到" in result["error"]


def test_rate_limit_without_release_page_still_explains(monkeypatch):
    import urllib.error

    def fake_urlopen(request, timeout=0):
        raise urllib.error.HTTPError(request.full_url, 403, "rate limit exceeded", {}, None)

    monkeypatch.setattr(update.urllib.request, "urlopen", fake_urlopen)
    result = update.check_for_update("0.5.0", repo="o/r")
    assert result["has_update"] is False
    assert "限流" in result["error"]
    assert "发布页也没取到" in result["error"]
