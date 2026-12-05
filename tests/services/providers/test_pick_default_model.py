"""默认模型的挑选规则。

背景：模型列表的顺序由服务端决定（Ollama 是"最近使用优先"），实测常常把
**视觉模型** ``qwen2.5vl:3b`` 排在最前。视觉模型在 Ollama 里不支持工具调用，
默认模型选成它，"联网搜索"会直接报 ``does not support tools``——用户以为开了
搜索，其实一次都没搜过。
"""
from __future__ import annotations

import pytest

from nexus_ai.services.providers.service import pick_default_model


def test_picks_first_plain_chat_model():
    assert pick_default_model(["qwen2.5:3b", "qwen2.5:0.5b"]) == "qwen2.5:3b"


def test_skips_vision_model():
    models = ["qwen2.5vl:3b", "qwen2.5:3b"]
    assert pick_default_model(models) == "qwen2.5:3b"


def test_skips_vision_model_with_separate_tag():
    models = ["qwen3-vl:8b", "qwen2.5:3b"]
    assert pick_default_model(models) == "qwen2.5:3b"


def test_skips_embedding_model():
    models = ["bge-m3:latest", "qwen2.5:3b"]
    assert pick_default_model(models) == "qwen2.5:3b"


def test_skips_speech_model():
    models = ["whisper-large-v3", "qwen2.5:3b"]
    assert pick_default_model(models) == "qwen2.5:3b"


def test_keeps_general_vl_name_that_is_not_vision():
    """带 vl 字样但不是视觉模型的（例如 'palmyra'）不能被误杀。"""
    assert pick_default_model(["palmyra-creative-v2"]) == "palmyra-creative-v2"


def test_falls_back_to_first_when_everything_filtered():
    assert pick_default_model(["qwen2.5vl:3b"]) == "qwen2.5vl:3b"


def test_empty_list_returns_empty_string():
    assert pick_default_model([]) == ""


@pytest.mark.parametrize(
    "models,expected",
    [
        (["qwen2.5:3b", "qwen2.5vl:3b"], "qwen2.5:3b"),
        (["sushi-coder:latest", "deepseek-heretic:latest"], "sushi-coder:latest"),
    ],
)
def test_real_ollama_ordering(models, expected):
    assert pick_default_model(models) == expected
