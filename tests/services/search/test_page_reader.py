"""网页正文读取：HTML 清洗、编码、截断与错误处理。"""
from __future__ import annotations

import httpx
import pytest

from nexus_ai.services.search.page import (
    PageContent,
    PageReadError,
    PageReader,
    html_to_text,
)
from nexus_ai.services.search.service import SearchService

ARTICLE_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>开封今日天气</title>
<style>.a{color:red}</style></head>
<body>
<nav><a href="/">首页</a></nav>
<script>var x = 1;</script>
<h1>开封今天晴</h1>
<p>白天最高气温 12 度，夜间最低 2 度。</p>
<div>风力：西北风 3 级</div>
<footer>版权所有</footer>
</body></html>"""


class _Backend:
    name = "fake"

    def is_available(self):
        return (True, "")

    def search(self, query, limit=5):
        return []


def test_html_to_text_keeps_article_and_drops_chrome():
    title, text = html_to_text(ARTICLE_HTML)
    assert title == "开封今日天气"
    assert "开封今天晴" in text
    assert "最高气温 12 度" in text
    assert "西北风 3 级" in text
    assert "var x" not in text, "脚本内容不该出现"
    assert "color:red" not in text, "样式不该出现"
    assert "首页" not in text and "版权所有" not in text

    assert "\n" in text, "块级元素之间应保留换行"


def test_html_to_text_survives_broken_markup():
    title, text = html_to_text("<p>未闭合 <b>粗体 <div>下一段")
    assert "下一段" in text
    assert title == ""


def _mock_client(monkeypatch, body: bytes, *, content_type="text/html; charset=utf-8", status=200):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, headers={"content-type": content_type}, content=body)

    transport = httpx.MockTransport(handler)
    real_client = httpx.Client

    def fake_client(*args, **kwargs):
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", fake_client)


def test_reader_extracts_page(monkeypatch):
    _mock_client(monkeypatch, ARTICLE_HTML.encode("utf-8"))
    page = PageReader().read("https://example.com/weather")
    assert isinstance(page, PageContent)
    assert page.title == "开封今日天气"
    assert "最高气温 12 度" in page.text
    assert page.truncated is False


def test_reader_truncates_long_page(monkeypatch):
    long_html = "<html><body><p>" + ("很长的正文。" * 2000) + "</p></body></html>"
    _mock_client(monkeypatch, long_html.encode("utf-8"))
    page = PageReader().read("https://example.com/long", max_chars=500)
    assert page.truncated is True
    assert len(page.text) <= 520
    assert "已截断" in page.text


def test_reader_decodes_gbk_page(monkeypatch):
    body = '<html><head><meta charset="gbk"><title>中文页</title></head><body><p>这是国标编码</p></body></html>'
    _mock_client(
        monkeypatch,
        body.encode("gbk"),
        content_type="text/html",
    )
    page = PageReader().read("https://example.com/gbk")
    assert page.title == "中文页"
    assert "这是国标编码" in page.text


def test_reader_handles_json(monkeypatch):
    _mock_client(monkeypatch, b'{"a":1,"b":"x"}', content_type="application/json")
    page = PageReader().read("https://example.com/api")
    assert '"a": 1' in page.text


def test_reader_rejects_bad_url():
    with pytest.raises(PageReadError):
        PageReader().read("file:///etc/passwd")
    with pytest.raises(PageReadError):
        PageReader().read("not a url")


def test_reader_reports_http_error(monkeypatch):
    _mock_client(monkeypatch, b"nope", status=404)
    with pytest.raises(PageReadError) as info:
        PageReader().read("https://example.com/missing")
    assert "404" in str(info.value)


def test_search_service_fetch_safe_never_raises(monkeypatch):
    _mock_client(monkeypatch, b"<html><body><p>ok</p></body></html>")
    service = SearchService(_Backend())
    page, error = service.fetch_safe("https://example.com/ok")
    assert error == ""
    assert "ok" in page.text

    page, error = service.fetch_safe("bad-url")
    assert page is None
    assert error


def test_format_page_for_prompt():
    block = SearchService.format_page_for_prompt(
        PageContent(url="https://e.com/a", title="标题", text="正文内容")
    )
    assert "【网页正文】标题" in block
    assert "https://e.com/a" in block
    assert "正文内容" in block
