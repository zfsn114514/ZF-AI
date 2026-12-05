"""搜索后端抽象。

搜索**不绑定**某一个引擎：接口很小，实现可以随时换（本地 HTML 解析、
官方搜索 API、自建 SearxNG……）。UI 与聊天层只依赖这里的协议。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

__all__ = ["SearchResult", "SearchBackend", "SearchError"]


class SearchError(RuntimeError):
    """搜索失败（网络不通 / 引擎返回异常 / 没有结果）。"""


@dataclass(frozen=True)
class SearchResult:
    """一条搜索结果。"""

    title: str = ""
    url: str = ""
    snippet: str = ""

    def as_dict(self) -> dict[str, str]:
        return {"title": self.title, "url": self.url, "snippet": self.snippet}


@runtime_checkable
class SearchBackend(Protocol):
    """搜索引擎后端。"""

    name: str

    def is_available(self) -> tuple[bool, str]:
        """返回 ``(是否可用, 原因)``。"""
        ...

    def search(self, query: str, limit: int = 5) -> list[SearchResult]:
        """搜索并返回结果（按相关度排序）。失败抛 :class:`SearchError`。"""
        ...
