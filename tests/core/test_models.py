"""``nexus_ai.core.models`` 与 UI 契约数据类的**同构性**测试。

这是分层架构的关键防线：``core.models`` 是业务层的唯一导入源，
``ui.viewmodels.interfaces`` 是 UI 侧的契约副本，二者字段一旦漂移，
就会出现"业务层填了字段、UI 读不到"或反之的隐蔽 bug。
"""
from __future__ import annotations

import importlib
import inspect
from dataclasses import MISSING, fields, is_dataclass
from typing import get_args

import pytest

from nexus_ai.core import models as core_models
from nexus_ai.ui.viewmodels import interfaces as ui_contract

#: (core.models 中的类名, interfaces 中的类名)
#: V0.2 起扩展到记忆 / 关系 / 日记 / 虚拟事件 / 人格 / 模型绑定 / 编译上下文。
PAIRS = [
    ("Character", "Character"),
    ("ChatMessage", "ChatMessage"),
    ("ProviderConfig", "ProviderConfig"),
    ("ConnectionTestResult", "ConnectionTestResult"),
    ("ProviderStatus", "ProviderStatus"),
    ("Memory", "Memory"),
    ("Relationship", "Relationship"),
    ("JournalEntry", "JournalEntry"),
    ("SimEvent", "SimEvent"),
    ("PersonaSpec", "PersonaSpec"),
    ("PersonaCompileResult", "PersonaCompileResult"),
    ("ModelBinding", "ModelBinding"),
    ("PromptContext", "PromptContext"),
]


def _field_signature(dataclass_type) -> list[tuple]:
    """把 dataclass 的字段压成可比较的签名。"""
    signature = []
    for f in fields(dataclass_type):
        factory = None
        if f.default_factory is not MISSING:  # type: ignore[misc]
            factory = getattr(f.default_factory, "__name__", repr(f.default_factory))
        default = "<factory>" if factory else f.default
        signature.append((f.name, str(f.type), repr(default), factory))
    return signature


@pytest.mark.parametrize(("core_name", "ui_name"), PAIRS)
def test_dataclass_field_parity(core_name: str, ui_name: str) -> None:
    """字段名、顺序、类型、默认值必须完全一致。"""
    core_cls = getattr(core_models, core_name)
    ui_cls = getattr(ui_contract, ui_name)

    assert is_dataclass(core_cls) and is_dataclass(ui_cls)
    assert _field_signature(core_cls) == _field_signature(ui_cls), (
        f"{core_name} 与 interfaces.{ui_name} 字段不一致："
        f"core={_field_signature(core_cls)} ui={_field_signature(ui_cls)}"
    )


def test_role_and_state_literals_match() -> None:
    assert get_args(core_models.Role) == get_args(ui_contract.Role)
    assert get_args(core_models.ProviderState) == get_args(ui_contract.ProviderState)


def test_public_exports_complete() -> None:
    for name in ("Character", "ChatMessage", "ProviderConfig",
                 "ConnectionTestResult", "ProviderStatus", "Role", "ProviderState",
                 "Memory", "MemoryKind", "MemorySource",
                 "Relationship", "JournalEntry", "SimEvent",
                 "PersonaSpec", "PersonaCompileResult", "PromptContext",
                 "ModelBinding"):
        assert name in core_models.__all__
        assert hasattr(core_models, name)


def test_default_factory_not_shared_between_instances() -> None:
    """可变默认值必须各自独立，否则一个角色改 tags 会污染另一个角色。"""
    a = core_models.Character(id="a", name="A")
    b = core_models.Character(id="b", name="B")
    a.tags.append("治愈")
    assert b.tags == []

    msg = core_models.ConnectionTestResult(ok=True)
    msg.model_list.append("m1")
    assert core_models.ConnectionTestResult(ok=True).model_list == []


def test_character_defaults() -> None:
    c = core_models.Character(id="x", name="林小柔")
    assert (c.persona, c.greeting, c.avatar_color, c.model_id) == ("", "", "", "")
    assert c.tags == []
    assert (c.created_at, c.updated_at) == ("", "")


def test_provider_status_defaults_to_disconnected() -> None:
    assert core_models.ProviderStatus().state == "disconnected"
    cfg = core_models.ProviderConfig(id="p", name="P")
    assert cfg.provider_type == "openai_compatible"
    assert cfg.enabled is True


@pytest.mark.parametrize("module_name", ["models", "config", "logging"])
def test_core_never_imports_ui_layer(module_name: str) -> None:
    """分层铁律：core 不得依赖 ui / services / db。"""
    module = importlib.import_module(f"nexus_ai.core.{module_name}")
    source = inspect.getsource(module)
    code_lines = [
        line for line in source.splitlines()
        if line.strip().startswith(("import ", "from ")) and "nexus_ai" in line
    ]
    forbidden = [
        line for line in code_lines
        if any(pkg in line for pkg in ("nexus_ai.ui", "nexus_ai.services",
                                       "nexus_ai.db", "nexus_ai.runtime"))
    ]
    assert not forbidden, f"{module_name} 违反分层依赖：{forbidden}"
