"""搜索服务：给聊天链路提供"联网查资料"的能力。

用法::

    results = search_service.search("今天日期", limit=5)
    block = search_service.format_for_prompt(results)

服务层只负责"搜到东西"和"把东西整理成模型看得懂的文本"，
不关心模型怎么用——那是聊天服务的事。
"""
from __future__ import annotations

import logging
import threading

from .backend import SearchBackend, SearchError, SearchResult
from .page import DEFAULT_MAX_CHARS, PageContent, PageReadError, PageReader
from .web import BingWebBackend

logger = logging.getLogger(__name__)

__all__ = [
    "SearchService",
    "SearchError",
    "SearchResult",
    "PageContent",
    "PageReadError",
    "create_search_service",
]

#: 单条摘要的最大长度（太长会把模型的注意力冲掉）
_MAX_SNIPPET_CHARS = 400


class SearchService:
    """联网搜索 + 网页阅读服务。"""

    def __init__(
        self,
        backend: SearchBackend | None = None,
        *,
        reader: PageReader | None = None,
    ) -> None:
        self._backend = backend or BingWebBackend()
        self._reader = reader or PageReader()
        self._lock = threading.Lock()
        self._fetch_lock = threading.Lock()

    @property
    def backend_name(self) -> str:
        return getattr(self._backend, "name", "unknown")

    def is_available(self) -> tuple[bool, str]:
        try:
            return self._backend.is_available()
        except Exception as exc:  # noqa: BLE001
            return (False, f"搜索服务不可用：{exc}")

    def search(self, query: str, limit: int = 5) -> list[SearchResult]:
        """搜索；失败抛 :class:`SearchError`。"""
        with self._lock:
            return self._backend.search(query, limit=limit)

    def search_safe(self, query: str, limit: int = 5) -> tuple[list[SearchResult], str]:
        """搜索但不抛异常——返回 ``(结果, 错误说明)``。"""
        try:
            return (self.search(query, limit=limit), "")
        except SearchError as exc:
            logger.warning("联网搜索失败（%s）：%s", query, exc)
            return ([], str(exc))
        except Exception as exc:  # noqa: BLE001
            logger.warning("联网搜索异常（%s）：%s", query, exc)
            return ([], f"{type(exc).__name__}: {exc}")

    def fetch(self, url: str, max_chars: int = DEFAULT_MAX_CHARS) -> PageContent:
        """读取网页正文；失败抛 :class:`PageReadError`。"""
        with self._fetch_lock:
            return self._reader.read(url, max_chars=max_chars)

    def fetch_safe(
        self, url: str, max_chars: int = DEFAULT_MAX_CHARS
    ) -> tuple[PageContent | None, str]:
        """读取网页但不抛异常——返回 ``(正文, 错误说明)``。"""
        try:
            return (self.fetch(url, max_chars=max_chars), "")
        except PageReadError as exc:
            logger.warning("读取网页失败（%s）：%s", url, exc)
            return (None, str(exc))
        except Exception as exc:  # noqa: BLE001
            logger.warning("读取网页异常（%s）：%s", url, exc)
            return (None, f"{type(exc).__name__}: {exc}")

    @staticmethod
    def format_for_prompt(results: list[SearchResult]) -> str:
        """把结果整理成给模型看的文本块。"""
        if not results:
            return ""
        lines = ["【联网搜索结果】"]
        for index, item in enumerate(results, 1):
            title = item.title or "(无标题)"
            snippet = (item.snippet or "")[:_MAX_SNIPPET_CHARS]
            lines.append(f"{index}. {title}\n   来源：{item.url}\n   摘要：{snippet}")
        lines.append("（以上为实时搜索结果，请据此作答，并注明信息来源）")
        return "\n".join(lines)

    @staticmethod
    def format_page_for_prompt(page: PageContent) -> str:
        """把网页正文整理成给模型看的文本块。"""
        if page is None or not page.text:
            return ""
        title = page.title or "(无标题)"
        lines = [
            f"【网页正文】{title}",
            f"来源：{page.url}",
            page.text,
        ]
        return "\n".join(lines)


def create_search_service() -> SearchService:
    """零参工厂（供 runtime 探测）。"""
    return SearchService()
