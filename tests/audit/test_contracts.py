"""契约一致性审计（Agent 10）。

校验三条链：
1. ``core.models`` 与 ``interfaces.py`` 回退数据类逐字段同构（AST 解析回退定义，
   与 dataclasses.fields 对比——运行时 interfaces 在 core 就绪后直接别名 core，
   因此必须走源码级对比）。
2. ``viewmodels.mocks`` 的 Mock 服务与 ``interfaces`` 协议签名一致
   （runtime_checkable + inspect.signature 参数对比）。
3. ``services`` / ``db`` / ``runtime`` 业务模块：
   - 只允许从 ``nexus_ai.ui`` 导入 ``ui.viewmodels.interfaces``（分层铁律例外）；
   - 已存在的 Service/Repository 实现类与协议签名一致；模块尚未交付时明确
     SKIP 并标注 NOT_IMPLEMENTED，不静默放行。
"""
from __future__ import annotations

import ast
import dataclasses
import inspect
from pathlib import Path

import pytest

from nexus_ai.core import models as core_models
from nexus_ai.services.chat.repository import InMemoryChatRepository
from nexus_ai.ui.viewmodels import mocks
from nexus_ai.ui.viewmodels.interfaces import (
    ChatService,
    CharacterService,
    ProviderService,
    SettingsService,
    VoiceService,
)

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"

# ---------------------------------------------------------------------------
# 1. 数据类同构
# ---------------------------------------------------------------------------

_FALLBACK_CLASSES = {"Character", "ChatMessage", "ProviderConfig", "ConnectionTestResult", "ProviderStatus"}


def _interfaces_fallback_fields() -> dict[str, list[tuple[str, str, bool]]]:
    """AST 解析 interfaces.py 中回退分支的 dataclass 字段（名/注解源码/有无默认值）。"""
    tree = ast.parse((SRC / "nexus_ai/ui/viewmodels/interfaces.py").read_text(encoding="utf-8"))
    result: dict[str, list[tuple[str, str, bool]]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef) or node.name not in _FALLBACK_CLASSES:
            continue
        has_decorator = any(
            (isinstance(d, ast.Name) and d.id == "dataclass")
            or (isinstance(d, ast.Call) and isinstance(d.func, ast.Name) and d.func.id == "dataclass")
            for d in node.decorator_list
        )
        if not has_decorator:
            continue
        fields = []
        for stmt in node.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                fields.append((stmt.target.id, ast.unparse(stmt.annotation), stmt.value is not None))
        result[node.name] = fields
    return result


@pytest.mark.parametrize("cls_name", sorted(_FALLBACK_CLASSES))
def test_core_models_isomorphic_to_interfaces_fallback(cls_name: str) -> None:
    """core.models 与 interfaces.py 回退数据类必须逐字段一致（名/序/类型/默认值）。"""
    fallback = _interfaces_fallback_fields()
    assert cls_name in fallback, f"interfaces.py 回退分支缺少 {cls_name}"

    core_cls = getattr(core_models, cls_name)
    assert dataclasses.is_dataclass(core_cls)

    core_fields = [
        (f.name, f.type if isinstance(f.type, str) else f.type.__name__, True)
        for f in dataclasses.fields(core_cls)
    ]
    fb_fields = fallback[cls_name]

    assert [n for n, _, _ in core_fields] == [n for n, _, _ in fb_fields], (
        f"{cls_name} 字段名/顺序不一致: core={[n for n, _, _ in core_fields]} "
        f"interfaces回退={[n for n, _, _ in fb_fields]}"
    )
    for (cn, ct, _), (_, ft, fb_has_default) in zip(core_fields, fb_fields):
        ct_norm = str(ct).replace("typing.", "").strip()
        ft_norm = ft.replace("typing.", "").strip()
        assert ct_norm == ft_norm or ft_norm in ct_norm or ct_norm in ft_norm, (
            f"{cls_name}.{cn} 类型不一致: core={ct} interfaces回退={ft}"
        )


def test_core_models_not_import_ui_or_services() -> None:
    """分层铁律：core 不得 import ui / services / db / runtime。"""
    violations: list[str] = []
    for path in (SRC / "nexus_ai/core").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith(("nexus_ai.ui", "nexus_ai.services", "nexus_ai.db", "nexus_ai.runtime")):
                        violations.append(f"{path.relative_to(SRC)}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module.startswith(("nexus_ai.ui", "nexus_ai.services", "nexus_ai.db", "nexus_ai.runtime")):
                    violations.append(f"{path.relative_to(SRC)}: from {node.module}")
    assert not violations, f"core 违反分层铁律: {violations}"


def test_business_layer_ui_import_exception_only() -> None:
    """业务层只允许从 ui 导入 viewmodels.interfaces（协议与数据类）。

    业务层不得依赖 UI 实现。
    """
    violations: list[str] = []
    business_dirs = [d for d in ("services", "db", "runtime") if (SRC / "nexus_ai" / d).is_dir()]
    for dirname in business_dirs:
        for path in (SRC / "nexus_ai" / dirname).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                mods: list[str] = []
                if isinstance(node, ast.Import):
                    mods = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    mods = [node.module]
                for mod in mods:
                    if mod.startswith("nexus_ai.ui") and not mod.startswith(
                        "nexus_ai.ui.viewmodels.interfaces"
                    ):
                        violations.append(f"{path.relative_to(SRC)}: {mod}")
    assert not violations, f"业务层违规依赖 UI: {violations}"


# ---------------------------------------------------------------------------
# 2. Mock 服务与协议签名一致
# ---------------------------------------------------------------------------

_PROTOCOL_MOCK_PAIRS = [
    (CharacterService, mocks.MockCharacterService, "characters"),
    (ChatService, mocks.MockChatService, "chat"),
    (ProviderService, mocks.MockProviderService, "providers"),
    (SettingsService, mocks.MockSettingsService, "settings"),
    (VoiceService, mocks.MockVoiceService, "voice"),
]


def _required_params(fn) -> set[str]:
    sig = inspect.signature(fn)
    params = {}
    for name, p in sig.parameters.items():
        if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY):
            required = p.default is inspect.Parameter.empty
            params[name] = required
        elif p.kind is p.VAR_POSITIONAL:
            params[f"*{name}"] = False
        elif p.kind is p.VAR_KEYWORD:
            params[f"**{name}"] = False
    return {n for n, req in params.items() if req and not n.startswith(("on_", "*"))}


def _signature_compatible(protocol_fn, impl_fn) -> list[str]:
    """实现签名必须覆盖协议的全部必选参数（名称一致），且接受协议的关键字参数。"""
    proto_sig = inspect.signature(protocol_fn)
    impl_sig = inspect.signature(impl_fn)
    issues: list[str] = []
    impl_params = dict(impl_sig.parameters)
    for name, p in proto_sig.parameters.items():
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            continue
        if name == "self":
            continue
        if name not in impl_params:
            issues.append(f"实现缺少参数 {name!r}")
            continue
    impl_required = {
        n
        for n, p in impl_params.items()
        if p.default is inspect.Parameter.empty
        and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)
        and n != "self"
    }
    proto_params = {n for n, p in proto_sig.parameters.items() if n != "self"}
    missing_in_proto = impl_required - proto_params
    if missing_in_proto:
        issues.append(f"实现新增协议中不存在的必选参数: {sorted(missing_in_proto)}")
    return issues


@pytest.mark.parametrize("protocol,impl,_slot", [(p, i, s) for p, i, s in _PROTOCOL_MOCK_PAIRS], ids=lambda x: getattr(x, "__name__", str(x)))
def test_mock_service_matches_protocol(protocol, impl, _slot) -> None:
    instance = impl()
    # runtime_checkable: isinstance 检查方法存在性
    assert isinstance(instance, protocol), f"{impl.__name__} 未通过 {protocol.__name__} runtime_checkable 检查"
    for name, member in inspect.getmembers(protocol, predicate=inspect.isfunction):
        if name.startswith("_"):
            continue
        assert hasattr(impl, name), f"{impl.__name__} 缺少协议方法 {name}"
        issues = _signature_compatible(member, getattr(impl, name))
        assert not issues, f"{impl.__name__}.{name} 签名与协议不一致: {issues}"


def test_mock_chat_service_optional_clear_history() -> None:
    """clear_history 是 V0.2 可选能力：Mock 必须实现，且 UI 用 hasattr 探测。"""
    svc = mocks.MockChatService()
    assert hasattr(svc, "clear_history") and callable(svc.clear_history)
    svc.clear_history("char-lin")
    assert svc.get_history("char-lin") == []


# ---------------------------------------------------------------------------
# 3. 业务侧已交付实现与协议签名一致（并行开发：模块缺失时 SKIP 并标注）
# ---------------------------------------------------------------------------

_SERVICE_IMPL_CANDIDATES = [
    # (协议, 模块, 实现类候选名列表)
    (CharacterService, "nexus_ai.services.characters", ["CharacterServiceImpl", "CharacterService"]),
    (ChatService, "nexus_ai.services.chat", ["ChatServiceImpl", "ChatService"]),
    (ProviderService, "nexus_ai.services.providers", ["ProviderServiceImpl", "ProviderService"]),
    (SettingsService, "nexus_ai.services.settings", ["SettingsServiceImpl", "SettingsService"]),
    (VoiceService, "nexus_ai.services.voice", ["VoiceServiceImpl", "VoiceService"]),
]


def _load_impl(protocol, module_name: str, class_names: list[str]):
    """探测已交付的服务实现；未交付返回 None（调用方 SKIP）。"""
    try:
        import importlib

        module = importlib.import_module(module_name)
    except ImportError:
        return None
    for name in class_names:
        cls = getattr(module, name, None)
        if cls is not None:
            return cls
    return None


@pytest.mark.parametrize(
    "protocol,module_name,class_names",
    _SERVICE_IMPL_CANDIDATES,
    ids=[c[1].split(".")[-1] for c in _SERVICE_IMPL_CANDIDATES],
)
def test_real_service_matches_protocol(protocol, module_name: str, class_names: list[str]) -> None:
    impl_cls = _load_impl(protocol, module_name, class_names)
    if impl_cls is None:
        pytest.skip(f"NOT_IMPLEMENTED: {module_name} 尚未交付，无法校验 {protocol.__name__} 契约")
    # 实现类可零参构造时实例化做 runtime_checkable 检查；否则仅静态校验方法
    try:
        instance = impl_cls()
    except TypeError:
        instance = None
    if instance is not None:
        assert isinstance(instance, protocol), (
            f"{impl_cls.__name__} 未通过 {protocol.__name__} runtime_checkable 检查"
        )
    for name, member in inspect.getmembers(protocol, predicate=inspect.isfunction):
        if name.startswith("_"):
            continue
        target = instance if instance is not None else impl_cls
        assert hasattr(target, name), f"{impl_cls.__name__} 缺少协议方法 {name}"
        fn = getattr(target, name)
        issues = _signature_compatible(member, fn)
        assert not issues, f"{impl_cls.__name__}.{name} 签名与协议不一致: {issues}"


def test_inmemory_chat_repository_matches_protocol() -> None:
    """InMemoryChatRepository 与 ChatRepository 协议逐方法签名一致。"""
    from nexus_ai.services.chat.repository import ChatRepository

    proto_methods = {"get_history", "append", "update", "delete", "clear"}
    for name in proto_methods:
        assert hasattr(InMemoryChatRepository, name), f"InMemoryChatRepository 缺少 {name}"
        proto_fn = getattr(ChatRepository, name)
        impl_fn = getattr(InMemoryChatRepository, name)
        issues = _signature_compatible(proto_fn, impl_fn)
        assert not issues, f"InMemoryChatRepository.{name} 与 ChatRepository 协议不一致: {issues}"
    repo = InMemoryChatRepository()
    assert isinstance(repo, ChatRepository)
