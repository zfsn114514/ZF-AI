"""ServiceRegistry：运行时服务装配（粘合层核心）。

职责
----
按「模块路径 + 工厂函数名」约定逐个探测真实服务；探测成功且实例满足
UI 接口协议（``nexus_ai.ui.viewmodels.interfaces``）时接入真实服务，
否则自动降级为 Mock 兜底，并记录每个槽位的最终来源。

约定（V0.2 / V0.3 共 11 个槽位）
--------------------------------
===========================  ==========================================  ==============================
槽位                        模块                                        工厂函数
===========================  ==========================================  ==============================
characters                  ``nexus_ai.services.characters``            ``create_character_service``
chat                        ``nexus_ai.services.chat``                  ``create_chat_service``
providers                   ``nexus_ai.services.providers``             ``create_provider_service``
settings                    ``nexus_ai.services.settings``              ``create_settings_service``
voice                       ``nexus_ai.services.voice``                 ``create_voice_service``
memory                      ``nexus_ai.services.memory``                ``create_memory_service``
relationship                ``nexus_ai.services.relationship``          ``create_relationship_service``
journal                     ``nexus_ai.services.journal``               ``create_journal_service``
simulation                  ``nexus_ai.services.simulation``            ``create_simulation_service``
persona                     ``nexus_ai.services.characters.persona``    ``create_persona_compiler``
router                      ``nexus_ai.services.providers``             ``create_model_router``
===========================  ==========================================  ==============================

铁律
----
* 只 import 工厂函数名（``getattr(module, factory_name)``），
  **不 import 任何实现类的内部符号**。
* 探测/构造/协议校验任何一步失败都不抛出——降级 Mock 并记录原因。
* ``build_services()`` 之后可随时调用 :meth:`ServiceRegistry.close_real_services`
  尽力关闭真实服务实例（只调用服务自己暴露的 ``shutdown``/``close``/``stop``
  方法，绝不触碰外部进程）。
"""
from __future__ import annotations

import importlib
import inspect
import logging
import sys
from dataclasses import dataclass
from typing import Any, Callable

from nexus_ai.ui.viewmodels.interfaces import (
    CharacterService,
    ChatService,
    JournalService,
    MemoryService,
    PersonaCompilerProtocol,
    ProviderService,
    RelationshipService,
    Services,
    SettingsService,
    SimulationService,
    VoiceService,
)

logger = logging.getLogger("nexus_ai.runtime")


@dataclass(frozen=True)
class SlotConvention:
    """单个槽位的探测约定。

    Attributes:
        slot: 槽位名（与 ``Services`` 的字段名一致）。
        protocol: UI 侧协议；``None`` 表示该槽位尚无 UI 契约，
            此时只校验「构造成功」。
        candidates: 按优先级排列的 ``(模块路径, 属性名)`` 候选；
            属性可以是工厂函数或实现类。
        mock: 降级时使用的 Mock 类名。
    """

    slot: str
    protocol: type | None
    candidates: tuple[tuple[str, str], ...]
    mock: str


#: 槽位 -> 探测约定（单一事实源；``bootstrap.py`` 由这里生成自己的槽位表）
SLOT_CONVENTIONS: dict[str, SlotConvention] = {
    "characters": SlotConvention(
        slot="characters",
        protocol=CharacterService,
        candidates=(("nexus_ai.services.characters", "create_character_service"),),
        mock="MockCharacterService",
    ),
    "chat": SlotConvention(
        slot="chat",
        protocol=ChatService,
        candidates=(("nexus_ai.services.chat", "create_chat_service"),),
        mock="MockChatService",
    ),
    "providers": SlotConvention(
        slot="providers",
        protocol=ProviderService,
        candidates=(("nexus_ai.services.providers", "create_provider_service"),),
        mock="MockProviderService",
    ),
    "settings": SlotConvention(
        slot="settings",
        protocol=SettingsService,
        candidates=(("nexus_ai.services.settings", "create_settings_service"),),
        mock="MockSettingsService",
    ),
    "voice": SlotConvention(
        slot="voice",
        protocol=VoiceService,
        candidates=(("nexus_ai.services.voice", "create_voice_service"),),
        mock="MockVoiceService",
    ),
    "memory": SlotConvention(
        slot="memory",
        protocol=MemoryService,
        candidates=(("nexus_ai.services.memory", "create_memory_service"),),
        mock="MockMemoryService",
    ),
    "relationship": SlotConvention(
        slot="relationship",
        protocol=RelationshipService,
        candidates=(("nexus_ai.services.relationship", "create_relationship_service"),),
        mock="MockRelationshipService",
    ),
    "journal": SlotConvention(
        slot="journal",
        protocol=JournalService,
        candidates=(("nexus_ai.services.journal", "create_journal_service"),),
        mock="MockJournalService",
    ),
    "simulation": SlotConvention(
        slot="simulation",
        protocol=SimulationService,
        candidates=(("nexus_ai.services.simulation", "create_simulation_service"),),
        mock="MockSimulationService",
    ),
    "persona": SlotConvention(
        slot="persona",
        protocol=PersonaCompilerProtocol,
        candidates=(("nexus_ai.services.characters.persona", "create_persona_compiler"),),
        mock="MockPersonaService",
    ),
    "router": SlotConvention(
        slot="router",
        # 模型路由器尚无 UI 协议，只校验构造成功
        protocol=None,
        candidates=(("nexus_ai.services.providers", "create_model_router"),),
        mock="MockModelRouter",
    ),
}

#: 期望装配的槽位总数（启动冒烟据此核对「无灰色占位」）
EXPECTED_SLOT_COUNT = len(SLOT_CONVENTIONS)

MOCK_FACTORIES: dict[str, Callable[[], object]] = {}

#: ``Services`` 数据类之外的槽位（模型路由器只服务于装配层，不进 UI 契约）
_EXTRA_SLOTS = tuple(
    slot for slot in SLOT_CONVENTIONS if slot not in Services.__dataclass_fields__
)

#: 真实服务实例暴露的关闭方法候选（按优先级，命中第一个即停止）
_CLOSE_METHODS = ("shutdown", "close", "stop")


@dataclass(frozen=True)
class SlotReport:
    """单个服务槽位的装配结果。"""

    slot: str
    source: str  # "real" | "mock"
    module: str = ""
    factory: str = ""
    detail: str = ""  # 真实接入成功说明，或降级原因


def _accept_kwargs(target: Callable[..., Any], kwargs: dict[str, Any]) -> dict[str, Any]:
    """只保留目标可接受的构造参数（按签名过滤，不猜、不抛）。"""
    if not kwargs:
        return {}
    try:
        signature = inspect.signature(target)
    except (TypeError, ValueError):  # 内建/C 扩展无法取签名
        return dict(kwargs)
    parameters = signature.parameters
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
        return dict(kwargs)
    return {key: value for key, value in kwargs.items() if key in parameters}


class ServiceRegistry:
    """按约定探测真实服务并装配 ``Services``；失败槽位自动 Mock 兜底。

    Args:
        force_mock: True 时跳过一切真实探测，全部使用 Mock（UI 开发/冒烟）。
        probe_overrides: 测试用覆盖表 ``{slot: 零参工厂}``。仅覆盖指定槽位，
            其余槽位仍走正常探测。注册表**不会**由此 import 任何实现符号。
        extra_kwargs: 按槽位注入的构造参数 ``{slot: {参数名: 值}}``，
            用于把持久层仓储等依赖注入真实服务。
    """

    def __init__(
        self,
        *,
        force_mock: bool = False,
        probe_overrides: dict[str, Callable[[], object]] | None = None,
        extra_kwargs: dict[str, dict[str, Any]] | None = None,
        mock_factories: dict[str, Callable[[], object]] | None = None,
    ) -> None:
        self.force_mock = force_mock
        self._overrides: dict[str, Callable[[], object]] = dict(probe_overrides or {})
        self._extra_kwargs: dict[str, dict[str, Any]] = dict(extra_kwargs or {})
        self._real_instances: dict[str, object] = {}
        self.reports: list[SlotReport] = []
        self._mock_factories = dict(mock_factories or {})

    # ------------------------------------------------------------------
    # 装配
    # ------------------------------------------------------------------
    def build_services(
        self,
        *,
        report: dict[str, str] | None = None,
        extra_kwargs: dict[str, dict[str, Any]] | None = None,
    ) -> Services:
        """按约定探测全部服务槽位并返回 ``Services``。

        每个槽位的最终来源都会写入 :attr:`reports`、日志与可选的
        ``report`` 字典（``{槽位: "real:模块.工厂" 或 "mock（原因）"}``）。
        ``extra_kwargs`` 用于本次装配额外注入的构造参数（与实例级注入合并）。
        """
        self.reports = []
        self._real_instances = {}
        merged_extra = dict(self._extra_kwargs)
        for slot, kwargs in (extra_kwargs or {}).items():
            merged_extra[slot] = {**merged_extra.get(slot, {}), **kwargs}
        values: dict[str, object] = {}
        for slot, convention in SLOT_CONVENTIONS.items():
            instance, slot_report = self._probe_slot(slot, convention, merged_extra)
            values[slot] = instance
            self.reports.append(slot_report)
            if report is not None:
                report[slot] = (
                    f"real:{slot_report.module}.{slot_report.factory}"
                    if slot_report.source == "real" and slot_report.module
                    else f"mock（{slot_report.detail}）"
                )
            logger.info(
                "[registry] slot=%-12s source=%-4s %s",
                slot,
                slot_report.source,
                slot_report.detail,
            )
        services = Services(**{k: v for k, v in values.items() if k not in _EXTRA_SLOTS})
        for slot in _EXTRA_SLOTS:
            # 装配层专属槽位（如模型路由器）：不进 UI 契约，但挂上去方便取用
            setattr(services, slot, values.get(slot))
        return services

    def _probe_slot(
        self, slot: str, convention: SlotConvention, extra: dict[str, dict[str, Any]]
    ) -> tuple[object, SlotReport]:
        """探测单个槽位；任何失败都降级 Mock，绝不抛出。"""
        if self.force_mock:
            return self._mock_fallback(slot, "force_mock=True，跳过真实探测")

        override = self._overrides.get(slot)
        if override is not None:
            try:
                instance = override()
            except Exception as exc:  # noqa: BLE001 - 覆盖工厂异常同样降级
                return self._mock_fallback(
                    slot, f"probe_override[{slot}] 抛出 {type(exc).__name__}: {exc}"
                )
            return self._accept(slot, instance, convention.protocol, f"probe_override[{slot}]")

        reasons: list[str] = []
        for module_name, attr in convention.candidates:
            try:
                module_obj = importlib.import_module(module_name)
            except Exception as exc:  # noqa: BLE001 - 模块缺失/加载失败都降级
                reasons.append(
                    f"未找到 {module_name}.{attr}（{type(exc).__name__}）"
                )
                continue
            target = getattr(module_obj, attr, None)
            if target is None:
                reasons.append(f"未找到 {module_name}.{attr}（属性缺失）")
                continue
            kwargs = _accept_kwargs(target, extra.get(slot, {}))
            try:
                instance = target(**kwargs)
            except Exception as exc:  # noqa: BLE001 - 服务构造失败不拖垮启动
                reasons.append(
                    f"{module_name}.{attr}() 构造失败（{type(exc).__name__}: {exc}）"
                )
                logger.warning(
                    "[registry] %s.%s() 构造失败（%s: %s）",
                    module_name,
                    attr,
                    type(exc).__name__,
                    exc,
                )
                continue
            accepted = self._accept(slot, instance, convention.protocol, f"{module_name}.{attr}")
            if accepted[1].source == "real":
                return accepted
            reasons.append(accepted[1].detail)
        return self._mock_fallback(slot, "|".join(reasons) if reasons else "absent")

    def _accept(
        self, slot: str, instance: object, protocol: type | None, origin: str
    ) -> tuple[object, SlotReport]:
        module_name, _, attr = origin.rpartition(".")
        if protocol is not None and not isinstance(instance, protocol):
            return self._mock_fallback(
                slot,
                f"{origin} 返回对象不满足 {protocol.__name__} 协议，降级 Mock",
            )
        self._real_instances[slot] = instance
        return instance, SlotReport(
            slot, "real", module=module_name, factory=attr, detail=f"{origin} 接入成功"
        )

    def _mock_fallback(self, slot: str, detail: str) -> tuple[object, SlotReport]:
        factory = self._mock_factories.get(slot)
        if factory is None:
            factory = MOCK_FACTORIES.get(slot)
        if factory is None:
            factory = _resolve_registered_mock(slot)
        if factory is None:
            raise RuntimeError(f"槽位 {slot!r} 无可用 Mock 兜底工厂")
        instance = factory()
        return instance, SlotReport(slot, "mock", detail=detail)


    # ------------------------------------------------------------------
    # 真实服务实例的生命周期
    # ------------------------------------------------------------------
    def real_service_slots(self) -> tuple[str, ...]:
        """本次 ``build_services()`` 中接入为真实服务的槽位名。"""
        return tuple(self._real_instances)

    def close_real_services(self) -> None:
        """尽力关闭真实服务实例（幂等）。

        只调用实例自身暴露的 ``shutdown`` / ``close`` / ``stop`` 方法；
        没有这些方法则跳过（外部 Provider 等不受控资源绝不强制处置）。
        单个服务关闭失败仅记录警告，不影响其余服务。
        """
        for slot, instance in list(self._real_instances.items()):
            for method_name in _CLOSE_METHODS:
                fn = getattr(instance, method_name, None)
                if not callable(fn):
                    continue
                try:
                    fn()
                    logger.info("[registry] %s: %s() 已调用", slot, method_name)
                except Exception as exc:  # noqa: BLE001 - 退出路径尽力而为
                    logger.warning(
                        "[registry] %s: %s() 失败（%s: %s），继续关闭其余服务",
                        slot,
                        method_name,
                        type(exc).__name__,
                        exc,
                    )
                break
        self._real_instances.clear()


def _resolve_registered_mock(slot: str) -> Callable[[], object] | None:
    """通过 bootstrap 注入的 UI Mock 模块引用解析工厂。"""
    module = sys.modules.get("nexus_ai.ui.viewmodels.mocks")
    if module is None:
        return None
    convention = SLOT_CONVENTIONS.get(slot)
    return getattr(module, convention.mock, None) if convention is not None else None


def build_services(
    *,
    force_mock: bool = False,
    probe_overrides: dict[str, Callable[[], object]] | None = None,
    extra_kwargs: dict[str, dict[str, Any]] | None = None,
    mock_factories: dict[str, Callable[[], object]] | None = None,
    report: dict[str, str] | None = None,
) -> Services:
    """模块级装配入口（``bootstrap.py`` 优先调用本函数）。"""
    registry = ServiceRegistry(
        force_mock=force_mock,
        probe_overrides=probe_overrides,
        extra_kwargs=extra_kwargs,
        mock_factories=mock_factories,
    )
    return registry.build_services(report=report)
