"""联网搜索服务。

- ``backend.py``：搜索后端协议与结果结构
- ``web.py``    ：Bing 网页搜索（免 Key，HTML 解析）
- ``page.py``   ：网页正文读取（HTML → 纯文本，免浏览器）
- ``service.py``：搜索服务（搜 + 读网页 + 整理成给模型看的文本）

零参工厂 :func:`create_search_service`。
"""

from .backend import SearchBackend, SearchError, SearchResult
from .page import PageContent, PageReadError, PageReader
from .service import SearchService, create_search_service
from .web import BingWebBackend

__all__ = [
    "SearchBackend",
    "SearchError",
    "SearchResult",
    "PageContent",
    "PageReadError",
    "PageReader",
    "SearchService",
    "BingWebBackend",
    "create_search_service",
]
