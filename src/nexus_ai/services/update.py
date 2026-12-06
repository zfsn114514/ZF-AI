"""检查 GitHub Releases 上是否有 ZF AI **桌面版**新版本。

应用内只做“发现更新 + 打开下载页”，不自动替换正在运行的安装包，
避免 Windows 上文件占用、签名和回滚带来的复杂度。

仓库里同时有桌面版（``v0.5.3``，资产是 setup.exe）和安卓版
（``android-v3.1.1``，资产是 .apk）的 Release。桌面端不能直接看
``/releases/latest``——那会拿到最新发布的安卓版；这里改为拉发布列表，
过滤掉安卓版后取版本号最大的桌面版。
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
from urllib.parse import unquote

DEFAULT_REPO = "zfsn114514/ZF-AI"
GITHUB_API_LIST = "https://api.github.com/repos/{repo}/releases?per_page=30"
GITHUB_RELEASES_ATOM = "https://github.com/{repo}/releases.atom"
GITHUB_RELEASES_HTML = "https://github.com/{repo}/releases"
ALLOWED_OPEN_HOSTS = ("github.com", "objects.githubusercontent.com")


def _version_key(value: str) -> tuple[int, ...]:
    """把 ``v0.5.0`` / ``0.5.0-beta.1`` 转成可比较的数字元组。"""
    numbers = re.findall(r"\d+", value or "")
    return tuple(int(n) for n in numbers[:4]) or (0,)


def _clean_version(value: str) -> str:
    return (value or "").strip().lstrip("vV")


def _is_android_release(release: dict[str, Any]) -> bool:
    """安卓发布的两种标记：tag 里带 android，或资产里有 .apk。"""
    tag = str(release.get("tag_name", "")).lower()
    if "android" in tag:
        return True
    for asset in release.get("assets") or []:
        if str(asset.get("name", "")).lower().endswith(".apk"):
            return True
    return False


def _pick_desktop_release(releases: list[dict[str, Any]]) -> dict[str, Any] | None:
    """从发布列表里挑版本号最大的桌面版，跳过草稿与安卓版。"""
    best: dict[str, Any] | None = None
    best_key: tuple[int, ...] = ()
    for release in releases:
        if not isinstance(release, dict) or release.get("draft"):
            continue
        if _is_android_release(release):
            continue
        tag = str(release.get("tag_name", ""))
        key = _version_key(_clean_version(tag))
        if best is None or key > best_key:
            best, best_key = release, key
    return best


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


def _tag_from_release_url(url: str) -> str:
    marker = "/releases/tag/"
    if marker not in url:
        return ""
    tag = url.split(marker, 1)[1].split("?", 1)[0].split("#", 1)[0]
    return unquote(tag).strip()


def _desktop_tag_from_atom(
    repo: str, *, timeout: float, user_agent: str
) -> tuple[str, str]:
    """GitHub API 被限流（403）时，从 releases.atom 里找最新的桌面版 tag。

    atom 里 ``<title>`` 是 Release 名称（“ZF AI 3.1.1”），真正的 tag 只在
    ``/releases/tag/<tag>`` 链接里，所以优先解析链接；安卓版会被跳过。
    拿不到就返回空字符串，由调用方决定怎么提示。
    """
    request = urllib.request.Request(
        GITHUB_RELEASES_ATOM.format(repo=repo),
        headers={"User-Agent": user_agent, "Accept": "application/atom+xml"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        xml = response.read(600_000).decode("utf-8", "ignore")

    best_tag = ""
    best_url = ""
    best_key: tuple[int, ...] = ()
    for block in re.findall(r"<entry>(.*?)</entry>", xml, re.S):
        link = re.search(r'<link[^>]+href="([^"]+)"', block)
        title = re.search(r"<title>(.*?)</title>", block, re.S)
        url = link.group(1) if link else ""
        tag = _tag_from_release_url(url)
        if not tag and title:
            tag = title.group(1).strip()
        tag = tag.strip()
        if not tag or "android" in tag.lower():
            continue
        key = _version_key(_clean_version(tag))
        if not best_tag or key > best_key:
            best_tag, best_url, best_key = tag, url, key
    return best_tag, best_url


def check_for_update(
    current_version: str,
    repo: str = "",
    *,
    timeout: float = 6.0,
) -> dict[str, Any]:
    """请求发布列表并比较桌面版版本，网络/仓库异常都转成可展示的结果。

    没有 token 时 ``api.github.com`` 很容易 403（按 IP 限流），所以 API 失败后
    会退回到 ``releases.atom`` 取桌面版 tag；两条路都失败才报错。
    """
    repo = (repo or os.environ.get("ZF_UPDATE_REPO") or DEFAULT_REPO).strip()
    current = _clean_version(current_version)
    result: dict[str, Any] = {
        "current": current,
        "latest": "",
        "has_update": False,
        "repo": repo,
        "url": GITHUB_RELEASES_HTML.format(repo=repo),
        "download_url": "",
        "notes": "",
        "published_at": "",
        "source": "api",
        "error": "",
    }
    if not repo or "/" not in repo:
        result["error"] = "更新仓库地址未配置"
        return result

    user_agent = f"ZF-AI/{current or '0.0.0'}"
    request = urllib.request.Request(
        GITHUB_API_LIST.format(repo=repo),
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": user_agent,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            result["error"] = "仓库还没有发布 Release"
        elif exc.code in (401, 403, 429):
            result["error"] = "GitHub API 限流（无 token 时按 IP 计数），正在改用发布页查询"
        else:
            result["error"] = f"检查更新失败（HTTP {exc.code}）"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        result["error"] = f"网络不可用：{getattr(exc, 'reason', exc)}"
    except (ValueError, json.JSONDecodeError):
        result["error"] = "GitHub 返回了无法解析的数据"
    else:
        if not isinstance(payload, list) or not payload:
            result["error"] = "仓库还没有发布 Release"
        else:
            release = _pick_desktop_release(payload)
            if release is None:
                result["error"] = "GitHub 上最近的发布都是安卓版，桌面版还没有新的 Release"
                result["url"] = GITHUB_RELEASES_HTML.format(repo=repo)
                return result
            latest = _clean_version(str(release.get("tag_name", "")))
            result.update(
                {
                    "latest": latest,
                    "has_update": bool(latest)
                    and _version_key(latest) > _version_key(current),
                    "url": str(release.get("html_url", result["url"])),
                    "download_url": _pick_asset(release),
                    "notes": str(release.get("body", ""))[:6000],
                    "published_at": str(release.get("published_at", "")),
                }
            )
            return result

    # API 走不通：退回 releases.atom 兜底（只拿得到版本号和页面地址）
    try:
        tag, page_url = _desktop_tag_from_atom(
            repo, timeout=min(timeout, 4.0), user_agent=user_agent
        )
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError):
        tag, page_url = "", ""
    if tag:
        latest = _clean_version(tag)
        result.update(
            {
                "latest": latest,
                "has_update": bool(latest)
                and _version_key(latest) > _version_key(current),
                "url": page_url or GITHUB_RELEASES_HTML.format(repo=repo),
                "download_url": page_url or GITHUB_RELEASES_HTML.format(repo=repo),
                "source": "releases_page",
                "error": "",
                "notes": "GitHub API 被限流，版本号取自发布页（下载按钮会打开该 Release 页面）。",
            }
        )
        return result
    result["error"] = (
        f"{result['error']}；发布页也没取到桌面版发布，"
        f"请稍后在浏览器打开 {result['url']}"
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
