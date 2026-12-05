"""联网搜索工具声明：日期必须现算，且不能污染常量。"""

from __future__ import annotations

from nexus_ai.services.chat.tools import (
    WEB_FETCH_TOOL,
    WEB_SEARCH_TOOL,
    build_web_search_tool,
    build_web_tools,
)


def test_builder_injects_today() -> None:
    tool = build_web_search_tool("2026-11-22")
    description = tool["function"]["description"]
    assert "2026-11-22" in description
    assert "今天是" in description


def test_builder_does_not_mutate_the_constant() -> None:
    before = WEB_SEARCH_TOOL["function"]["description"]
    build_web_search_tool("2030-01-01")
    assert WEB_SEARCH_TOOL["function"]["description"] == before
    assert "2030-01-01" not in before


def test_default_uses_system_date() -> None:
    import datetime

    today = datetime.date.today().strftime("%Y-%m-%d")
    assert today in build_web_search_tool()["function"]["description"]


def test_stale_example_date_is_gone() -> None:
    """描述里曾经写死「2026年3月14日」，模型会照抄成一个错误日期。"""
    assert "2026年3月14日" not in WEB_SEARCH_TOOL["function"]["description"]


def test_web_tools_expose_search_and_fetch() -> None:
    tools = build_web_tools("2026-12-05")
    names = [t["function"]["name"] for t in tools]
    assert names == ["web_search", "web_fetch"]
    assert "2026-12-05" in tools[0]["function"]["description"]
    assert tools[1]["function"]["parameters"]["required"] == ["url"]
    assert "网页" in tools[1]["function"]["description"]


def test_web_tools_are_copies() -> None:
    before = WEB_FETCH_TOOL["function"]["description"]
    tools = build_web_tools("2030-01-01")
    tools[1]["function"]["description"] = "被改了"
    assert WEB_FETCH_TOOL["function"]["description"] == before
