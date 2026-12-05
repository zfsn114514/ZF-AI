"""聊天层的**工具调用**支持（联网搜索）。

模型侧
------
把一个函数声明随请求发给模型；模型决定"要不要搜、搜什么"时，会回一段
``tool_calls``（OpenAI 兼容格式：``delta.tool_calls[].function.arguments``
是**分片**的 JSON 字符串，要按 index 拼起来）。

执行侧
------
本模块把分片拼成完整调用、取出参数、执行搜索，再把结果作为
``role="tool"`` 的消息塞回对话，让模型基于真实资料作答。

流式与非流式两种响应格式都兼容（Ollama 的原生 ``/api/chat`` 会把整个
``tool_calls`` 数组一次性给出）。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

logger = logging.getLogger(__name__)

__all__ = [
    "WEB_SEARCH_TOOL",
    "WEB_FETCH_TOOL",
    "build_web_search_tool",
    "build_web_tools",
    "ToolCall",
    "ToolCallAccumulator",
    "extract_tool_calls",
    "parse_tool_arguments",
]

#: 联网搜索工具的函数声明（OpenAI 兼容格式）
WEB_SEARCH_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": (
            "搜索互联网以获取**最新**信息（今天的新闻、实时数据、"
            "版本号、价格、天气等）。当问题依赖模型训练数据之外的"
            "事实时必须调用；不确定时也可以调用。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "搜索关键词，要具体（例如：上海 今天 天气）",
                }
            },
            "required": ["query"],
        },
    },
}


#: 读取网页正文工具（搜索结果只有摘要，需要细节时用它打开）
WEB_FETCH_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "web_fetch",
        "description": (
            "打开一个网页并读取它的正文。搜索结果的摘要不够、"
            "或者需要核对原文（公告、文档、新闻全文、数据表）时调用。"
            "参数 url 必须是完整网址，通常来自上一次 web_search 的结果。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "完整网址，例如 https://example.com/news/123",
                }
            },
            "required": ["url"],
        },
    },
}


def build_web_search_tool(today: str | None = None) -> dict[str, Any]:
    """带上"今天是几号"的搜索工具声明（每次请求现算）。

    为什么不能用一个常量：模型不知道真实日期，会把"今天"猜成训练数据里的
    某一天——实测它直接照抄了描述里的示例日期，搜出来的是两年前的旧闻。
    把当前日期写进工具说明，查询才会落在正确的时间范围。

    Args:
        today: 覆盖日期字符串（测试用）；默认取本机当天 ``YYYY-MM-DD``。
    """
    import datetime  # noqa: PLC0415 - 只有真正联网时才需要

    tool = json.loads(json.dumps(WEB_SEARCH_TOOL))  # 深拷贝，别改到常量
    date_text = today or datetime.date.today().strftime("%Y-%m-%d")
    tool["function"]["description"] += (
        f" 今天是 {date_text}；"
        f"涉及时间/日期的搜索请使用这一天（例如：上海 {date_text} 天气）。"
    )
    return tool


def build_web_tools(today: str | None = None) -> list[dict[str, Any]]:
    """联网工具集：搜索 + 读网页正文。

    两个工具一起给，模型才能「先搜到候选链接，再打开其中一条看全文」。
    """
    return [build_web_search_tool(today), json.loads(json.dumps(WEB_FETCH_TOOL))]


@dataclass
class ToolCall:
    """一次工具调用。"""

    id: str = ""
    name: str = ""
    arguments: dict[str, Any] = field(default_factory=dict)

    @property
    def query(self) -> str:
        """搜索关键词（web_search 的第一个参数）。"""
        value = self.arguments.get("query")
        return str(value or "").strip()

    @property
    def url(self) -> str:
        """网页地址（web_fetch 的第一个参数）。"""
        value = self.arguments.get("url")
        return str(value or "").strip()


def parse_tool_arguments(raw: str) -> dict[str, Any]:
    """把工具参数（JSON 字符串）解析成字典；坏 JSON 返回空字典。"""
    if not raw:
        return {}
    if isinstance(raw, dict):  # 已经是字典（部分后端直接给对象）
        return dict(raw)
    text = str(raw).strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except Exception:  # noqa: BLE001 - 坏 JSON 不该中断对话
        logger.warning("工具参数不是合法 JSON：%s", text[:120])
        return {}
    return parsed if isinstance(parsed, dict) else {}


class ToolCallAccumulator:
    """把流式返回的 ``tool_calls`` 分片拼成完整调用。"""

    def __init__(self) -> None:
        self._calls: dict[int, ToolCall] = {}

    def add_delta(self, delta: Any) -> None:
        """吃进一个 ``delta``（``tool_calls`` 数组）。"""
        if not isinstance(delta, dict):
            return
        for item in delta.get("tool_calls") or []:
            if not isinstance(item, dict):
                continue
            index = int(item.get("index") or 0)
            call = self._calls.setdefault(index, ToolCall())
            if item.get("id"):
                call.id = str(item["id"])
            function = item.get("function")
            if isinstance(function, dict):
                if function.get("name"):
                    call.name = str(function["name"])
                arguments = function.get("arguments")
                if isinstance(arguments, str):
                    call.arguments = parse_tool_arguments(arguments)
                elif isinstance(arguments, dict):
                    call.arguments = dict(arguments)

    def add_native(self, tool_calls: Any) -> None:
        """吃进 Ollama 原生格式的完整 ``tool_calls`` 数组。"""
        if not isinstance(tool_calls, list):
            return
        for index, item in enumerate(tool_calls):
            if not isinstance(item, dict):
                continue
            call = ToolCall(id=str(item.get("id") or ""))
            function = item.get("function")
            if isinstance(function, dict):
                call.name = str(function.get("name") or "")
                call.arguments = parse_tool_arguments(function.get("arguments") or "")
            self._calls[index] = call

    def calls(self) -> list[ToolCall]:
        return [c for _, c in sorted(self._calls.items()) if c.name]


def extract_tool_calls(payload: Any) -> list[ToolCall]:
    """从一条（非流式）响应里取出工具调用。"""
    accumulator = ToolCallAccumulator()
    if not isinstance(payload, dict):
        return []
    choices = payload.get("choices") or []
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        message = choice.get("message")
        if isinstance(message, dict):
            accumulator.add_native(message.get("tool_calls"))
            accumulator.add_delta(message.get("delta"))
    return accumulator.calls()


def tool_message(call: ToolCall, content: str) -> dict[str, Any]:
    """构造回给模型的 ``role="tool"`` 消息。"""
    return {
        "role": "tool",
        "tool_call_id": call.id,
        "name": call.name,
        "content": content,
    }


def assistant_tool_call_message(calls: Iterable[ToolCall]) -> dict[str, Any]:
    """构造记录"模型请求了工具"的那条 assistant 消息。"""
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.name,
                    "arguments": json.dumps(call.arguments, ensure_ascii=False),
                },
            }
            for call in calls
        ],
    }
