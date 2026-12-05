"""读取网页正文：把 HTML 变成模型能读的纯文本。

只用标准库解析（``html.parser`` + 正则），不引入 ``trafilatura`` /
``readability`` 这类重依赖：
- 去 ``script / style / svg / noscript / iframe`` 等不可读节点；
- 块级标签换行，行内标签保留空格；
- 压掉多余空白与空行，保留段落边界；
- 按字符数截断，并明确标注"已截断"，避免模型把半句话当真。
"""
from __future__ import annotations

import html
import json
import logging
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

__all__ = ["PageContent", "PageReadError", "PageReader", "html_to_text"]

#: 默认最多读多少字（够回答绝大多数问题，又不会把上下文冲掉）
DEFAULT_MAX_CHARS = 4000
#: 下载上限：防止误打开大文件把内存吃满
MAX_DOWNLOAD_BYTES = 3 * 1024 * 1024

_SKIP_TAGS = {
    "script",
    "style",
    "noscript",
    "svg",
    "iframe",
    "canvas",
    "template",
    "form",
    "nav",
    "footer",
    "aside",
}
_BLOCK_TAGS = {
    "p",
    "div",
    "br",
    "li",
    "tr",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "section",
    "article",
    "header",
    "blockquote",
    "pre",
    "table",
    "dd",
    "dt",
    "figure",
    "figcaption",
}

_WS = re.compile(r"[ \t\r\f\v\u00a0\u3000]+")
_MULTI_NEWLINE = re.compile(r"\n{3,}")
_CHARSET = re.compile(rb"charset=[\"']?([a-zA-Z0-9_\-]+)", re.I)


class PageReadError(RuntimeError):
    """读取网页失败（地址非法 / 网络错误 / 状态码异常）。"""


@dataclass(frozen=True)
class PageContent:
    """一页正文。"""

    url: str
    title: str
    text: str
    truncated: bool = False

    def as_dict(self) -> dict[str, object]:
        return {
            "url": self.url,
            "title": self.title,
            "text": self.text,
            "truncated": self.truncated,
        }


class _TextExtractor(HTMLParser):
    """HTML → 纯文本。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip_depth = 0
        self._in_title = False
        self.title = ""

    def handle_starttag(self, tag: str, attrs) -> None:  # noqa: ANN001 - 标准库签名
        tag = tag.lower()
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if tag == "title":
            self._in_title = True
            return
        if tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_startendtag(self, tag: str, attrs) -> None:  # noqa: ANN001
        if tag.lower() == "br":
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if tag == "title":
            self._in_title = False
            return
        if tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
            return
        if self._skip_depth:
            return
        if data.strip():
            self._parts.append(data)

    def text(self) -> str:
        raw = "".join(self._parts)
        raw = html.unescape(raw)
        raw = _WS.sub(" ", raw)
        lines = [line.strip() for line in raw.split("\n")]
        return _MULTI_NEWLINE.sub("\n\n", "\n".join(lines)).strip()


def _status_hint(status: int, url: str) -> str:
    """把状态码翻成模型/用户都能照做的说明。"""
    if status in {401, 403}:
        return (
            f"该站点拒绝自动访问（HTTP {status}，通常需要登录或人机验证）：{url}"
            "。请换一个来源，或只用搜索摘要。"
        )
    if status == 404:
        return f"页面不存在（HTTP 404）：{url}"
    if status == 429:
        return f"访问太频繁被限制（HTTP 429）：{url}。请稍后或换来源。"
    return f"网页返回 HTTP {status}：{url}"


def html_to_text(markup: str) -> tuple[str, str]:
    """返回 ``(标题, 正文)``；解析失败时退化为去标签的粗略文本。"""
    parser = _TextExtractor()
    try:
        parser.feed(markup)
        parser.close()
    except Exception as exc:  # noqa: BLE001 - 坏 HTML 不该让整次请求失败
        logger.debug("HTML 解析异常，退化到正则去标签：%s", exc)
        rough = re.sub(r"<[^>]+>", " ", markup)
        return "", _WS.sub(" ", html.unescape(rough)).strip()
    return _WS.sub(" ", parser.title).strip(), parser.text()


class PageReader:
    """抓取并清洗网页正文（免 Key，不依赖浏览器）。"""

    name = "http-reader"

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        max_bytes: int = MAX_DOWNLOAD_BYTES,
    ) -> None:
        self.timeout = timeout
        self.max_bytes = max_bytes

    def is_available(self) -> tuple[bool, str]:
        try:
            import httpx  # noqa: F401, PLC0415
        except Exception as exc:  # pragma: no cover
            return (False, f"未安装 httpx，无法读取网页：{exc}")
        return (True, "")

    def read(self, url: str, max_chars: int = DEFAULT_MAX_CHARS) -> PageContent:
        """读取网页正文；失败抛 :class:`PageReadError`。"""
        target = (url or "").strip()
        parsed = urlparse(target)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise PageReadError(f"不是有效的网址：{target[:120]}")

        try:
            import httpx
        except Exception as exc:  # pragma: no cover
            raise PageReadError(f"未安装 httpx：{exc}") from exc

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        try:
            with httpx.Client(
                timeout=httpx.Timeout(self.timeout),
                trust_env=False,
                follow_redirects=True,
                headers=headers,
            ) as client:
                with client.stream("GET", target) as response:
                    if response.status_code >= 400:
                        raise PageReadError(
                            _status_hint(response.status_code, target)
                        )
                    content_type = (response.headers.get("content-type") or "").lower()
                    chunks: list[bytes] = []
                    size = 0
                    for chunk in response.iter_bytes():
                        chunks.append(chunk)
                        size += len(chunk)
                        if size >= self.max_bytes:
                            break
                    raw = b"".join(chunks)
                    final_url = str(response.url)
        except PageReadError:
            raise
        except Exception as exc:  # noqa: BLE001 - 统一转成可读错误
            raise PageReadError(f"打开网页失败：{exc}") from exc

        text = self._decode(raw, content_type)
        title = ""
        if "json" in content_type:
            text = self._pretty_json(text)
        elif "html" in content_type or "<html" in text[:4000].lower():
            title, text = html_to_text(text)
        else:
            text = text.strip()

        text = text.strip()
        if not text:
            raise PageReadError(f"这个页面没有可读的正文：{target}")

        truncated = False
        limit = max(300, int(max_chars))
        if len(text) > limit:
            text = text[:limit].rstrip() + "\n……（内容过长，已截断）"
            truncated = True
        return PageContent(url=final_url or target, title=title, text=text, truncated=truncated)

    # ------------------------------------------------------------------
    def _decode(self, raw: bytes, content_type: str) -> str:
        """按头部 charset → meta charset → utf-8 → gbk 依次尝试。"""
        candidates: list[str] = []
        match = _CHARSET.search(content_type.encode("latin-1", "ignore"))
        if match:
            candidates.append(match.group(1).decode("ascii", "ignore"))
        head = raw[:4096]
        meta = _CHARSET.search(head)
        if meta:
            candidates.append(meta.group(1).decode("ascii", "ignore"))
        candidates.extend(["utf-8", "gb18030"])

        for name in candidates:
            charset = (name or "").lower()
            if charset in {"gb2312", "gbk"}:
                charset = "gb18030"
            if not charset:
                continue
            try:
                return raw.decode(charset)
            except (LookupError, UnicodeDecodeError):
                continue
        return raw.decode("utf-8", errors="replace")

    @staticmethod
    def _pretty_json(text: str) -> str:
        try:
            data = json.loads(text)
        except Exception:  # noqa: BLE001 - 不是合法 JSON 就原样返回
            return text
        return json.dumps(data, ensure_ascii=False, indent=2)
