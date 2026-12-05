"""基于网页搜索的搜索后端。

默认用 **Bing 中文版**的 HTML 结果页解析：无需 API Key、无需注册，
国内直连可用（DuckDuckGo 的 HTML 端点会对自动化请求返回反爬页，实测不可用）。

解析只用标准库（正则 + ``html.unescape``），不引入额外依赖。
"""
from __future__ import annotations

import html
import logging
import re
import time
from urllib.parse import parse_qs, unquote, urlparse

from .backend import SearchError, SearchResult

logger = logging.getLogger(__name__)

__all__ = ["BingWebBackend"]

#: 结果条目：``<li class="b_algo"> ... </li>``（class 可能带额外后缀）
_RESULT_ITEM = re.compile(
    r'<li class="b_algo[^"]*".*?(?=<li class="b_algo[^"]*"|</ol>)', re.S
)
#: 标题链接
_TITLE_LINK = re.compile(r'<h2>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.S)
#: 兜底：任何 h2 里的 http 链接（Bing 偶尔换版式）
_ANY_TITLE_LINK = re.compile(r'<h2[^>]*>\s*<a[^>]+href="(https?://[^"]+)"[^>]*>(.*?)</a>', re.S)
#: 摘要段落
_SNIPPET = re.compile(r'<p[^>]*>(.*?)</p>', re.S)
#: 去掉标签
_TAG = re.compile(r"<[^>]+>")

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def _clean(fragment: str) -> str:
    """去标签 + 还原实体 + 压空白。"""
    text = _TAG.sub(" ", fragment)
    text = html.unescape(text)
    text = text.replace(" ", " ")
    return re.sub(r"\s+", " ", text).strip()


class BingWebBackend:
    """Bing 网页搜索（HTML 解析，免 Key）。"""

    name = "bing-web"

    def __init__(
        self,
        *,
        base_url: str = "https://cn.bing.com/search",
        timeout: float = 12.0,
    ) -> None:
        self.base_url = base_url
        self.timeout = timeout

    def is_available(self) -> tuple[bool, str]:
        try:
            import httpx  # noqa: F401, PLC0415
        except Exception as exc:  # pragma: no cover - httpx 是硬依赖
            return (False, f"未安装 httpx，无法联网搜索：{exc}")
        return (True, "")

    def search(self, query: str, limit: int = 5) -> list[SearchResult]:
        query = (query or "").strip()
        if not query:
            raise SearchError("搜索关键词为空")
        try:
            import httpx
        except Exception as exc:  # pragma: no cover
            raise SearchError(f"未安装 httpx：{exc}") from exc

        headers = {
            "User-Agent": _UA,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Accept": "text/html,application/xhtml+xml",
        }
        results: list[SearchResult] = []
        last_error = ""
        # Bing 偶尔会返回一版没有结果条目的页面（限流/换版式）：
        # 重试一次通常就好，不重试会偶发"没有搜到结果"。
        for attempt in range(2):
            page = ""
            try:
                with httpx.Client(
                    timeout=httpx.Timeout(self.timeout),
                    trust_env=False,
                    follow_redirects=True,
                    headers=headers,
                ) as client:
                    params = {"q": query, "ensearch": "0"}
                    if attempt:
                        params["mkt"] = "zh-CN"
                    response = client.get(self.base_url, params=params)
                    response.raise_for_status()
                    page = response.text
            except Exception as exc:  # noqa: BLE001 - 统一转成 SearchError
                last_error = str(exc)
                continue

            results = self._parse(page, limit)
            if results:
                break
            if attempt == 0:
                time.sleep(0.8)

        if not results:
            detail = f"（{last_error}）" if last_error else ""
            raise SearchError(f"没有搜到结果（关键词：{query}）{detail}")
        return results

    # ------------------------------------------------------------------
    @staticmethod
    def _parse(page: str, limit: int) -> list[SearchResult]:
        results: list[SearchResult] = []
        for item in _RESULT_ITEM.findall(page):
            link = _TITLE_LINK.search(item)
            if link is None:
                continue
            url = html.unescape(link.group(1)).strip()
            title = _clean(link.group(2))
            if not url.startswith("http"):
                continue
            snippet = ""
            caption = _SNIPPET.search(item)
            if caption is not None:
                snippet = _clean(caption.group(1))
            results.append(SearchResult(title=title, url=url, snippet=snippet))
            if len(results) >= limit:
                break

        if results:
            return results

        # 版式变了（没有 b_algo 条目）：退化成"所有 h2 里的外链"
        for url, title_html in _ANY_TITLE_LINK.findall(page):
            url = html.unescape(url).strip()
            if "bing.com" in url:
                continue
            results.append(
                SearchResult(title=_clean(title_html), url=url, snippet="")
            )
            if len(results) >= limit:
                break
        return results

    @staticmethod
    def _unwrap(url: str) -> str:
        """还原 Bing 的跳转链接（``bing.com/ck/a?...u=...``）。"""
        if "bing.com/ck/a" not in url:
            return url
        query = parse_qs(urlparse(url).query)
        raw = query.get("u")
        if raw and raw[0].startswith("a1"):
            import base64

            try:
                padded = raw[0][2:] + "=" * (-len(raw[0][2:]) % 4)
                return unquote(base64.urlsafe_b64decode(padded).decode("utf-8"))
            except Exception:  # noqa: BLE001 - 解不开就用原链接
                return url
        return url
