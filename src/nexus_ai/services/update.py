"""检查 GitHub Releases 上是否有 ZF AI 新版本。

应用内只做“发现更新 + 打开下载页”，不自动替换正在运行的安装包，
避免 Windows 上文件占用、签名和回滚带来的复杂度。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Any

DEFAULT_REPO = "zfsn114514/ZF-AI"
GITHUB_API = "https://api.github.com/repos/{repo}/releases/latest"
ALLOWED_OPEN_HOSTS = ("github.com", "objects.githubusercontent.com")


def _version_key(value: str) -> tuple[int, ...]:
    """把 ``v0.5.0`` / ``0.5.0-beta.1`` 转成可比较的数字元组。"""
    numbers = re.findall(r"\d+", value or "")
    return tuple(int(n) for n in numbers[:4]) or (0,)


def _clean_version(value: str) -> str:
    return (value or "").strip().lstrip("vV")


def _pick_asset(release: dict[str, Any]) -> str:
    assets = release.get("assets") or []
    for asset in assets:
        name = str(asset.get("name", "")).lower()
        if name.endswith(".exe") and "setup" in name:
            return str(asset.get("browser_download_url", ""))
    for asset in assets:
        name = str(asset.get("name", "")).lower()
        if name.endswith((".exe", ".msi")):
            return str(asset.get("browser_download_url", ""))
    return str(release.get("html_url", ""))


def check_for_update(
    current_version: str,
    repo: str = "",
    *,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """请求最新 Release 并比较版本，网络/仓库异常都转成可展示的结果。"""
    repo = (repo or os.environ.get("ZF_UPDATE_REPO") or DEFAULT_REPO).strip()
    current = _clean_version(current_version)
    result: dict[str, Any] = {
        "current": current,
        "latest": "",
        "has_update": False,
        "repo": repo,
        "url": f"https://github.com/{repo}/releases",
        "download_url": "",
        "notes": "",
        "published_at": "",
        "error": "",
    }
    if not repo or "/" not in repo:
        result["error"] = "更新仓库地址未配置"
        return result

    request = urllib.request.Request(
        GITHUB_API.format(repo=repo),
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"ZF-AI/{current or '0.0.0'}",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            release = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            result["error"] = "仓库还没有发布 Release"
        elif exc.code in (401, 403):
            result["error"] = "GitHub 暂时拒绝了请求，请稍后再试"
        else:
            result["error"] = f"检查更新失败（HTTP {exc.code}）"
        return result
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        result["error"] = f"网络不可用：{getattr(exc, 'reason', exc)}"
        return result
    except (ValueError, json.JSONDecodeError):
        result["error"] = "GitHub 返回了无法解析的数据"
        return result

    latest = _clean_version(str(release.get("tag_name", "")))
    result.update(
        {
            "latest": latest,
            "has_update": bool(latest) and _version_key(latest) > _version_key(current),
            "url": str(release.get("html_url", result["url"])),
            "download_url": _pick_asset(release),
            "notes": str(release.get("body", ""))[:6000],
            "published_at": str(release.get("published_at", "")),
        }
    )
    return result


def open_external_url(url: str) -> None:
    """用系统默认浏览器打开 GitHub 链接；只允许 GitHub 域名，避免被当成任意协议跳板。"""
    from urllib.parse import urlparse

    parsed = urlparse(url)
    if parsed.scheme != "https" or not any(
        parsed.hostname == host or (parsed.hostname or "").endswith("." + host)
        for host in ALLOWED_OPEN_HOSTS
    ):
        raise ValueError("只允许打开 GitHub 的 https 链接")
    if sys.platform == "win32":
        os.startfile(url)  # noqa: S606 - Windows 打开默认浏览器
    elif sys.platform == "darwin":
        subprocess.Popen(["open", url])
    else:
        subprocess.Popen(["xdg-open", url])
