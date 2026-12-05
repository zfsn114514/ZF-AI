def _tool_round(name: str, arguments: str) -> dict:
    return {
        "choices": [
            {
                "message": {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": f"call-{name}",
                            "type": "function",
                            "function": {"name": name, "arguments": arguments},
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ]
    }


def test_all_search_failures_show_notice(monkeypatch):
    """搜了但一条结果都没有：要告诉用户，别让模型凭记忆编。"""

    class _Broken:
        def search_safe(self, query, limit=5):
            return ([], "没有搜到结果")

        def format_for_prompt(self, results):
            return ""

    notices: list[str] = []

    def fake_complete(request, options):
        return _tool_round("web_search", '{"query": "开封 天气"}')

    def fake_stream(request, options, on_chunk, cancel_check=None, **kw):
        on_chunk("大概十几度吧。")
        return "大概十几度吧。"

    monkeypatch.setattr("nexus_ai.services.chat.service.complete_chat", fake_complete)
    monkeypatch.setattr("nexus_ai.services.chat.service.stream_chat", fake_stream)

    from nexus_ai.services.chat.repository import InMemoryChatRepository
    from nexus_ai.services.chat.service import ChatRequestDefaults, ChatServiceImpl
    import threading

    svc = ChatServiceImpl(InMemoryChatRepository(), defaults=ChatRequestDefaults())
    svc.attach_search_service(_Broken())
    svc.attach_defaults_resolver(
        lambda _cid: ChatRequestDefaults(
            base_url="https://api.example.com/v1", api_key="k", model_id="m", web_search=True
        )
    )

    finished = threading.Event()

    def on_chunk(text):
        if "没有联网" in text:
            notices.append(text)

    svc.send_message(
        "c1", [], "开封天气", on_chunk=on_chunk,
        on_finished=lambda m: finished.set(), on_error=lambda e: finished.set(),
    )
    assert finished.wait(10)
    assert notices, "搜不到时应有提示"
    assert "没有联网成功" in notices[0]
