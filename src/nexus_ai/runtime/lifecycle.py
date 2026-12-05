"""应用生命周期：按依赖顺序装配组件，并提供统一的 shutdown。

启动顺序（依赖方向自上而下）
----------------------------
    config → db → settings → characters → providers → chat → voice

* ``config`` / ``db`` 是**可选前置组件**（Agent 01 / Agent 02），按约定探测
  （``nexus_ai.config.create_config`` / ``nexus_ai.db.create_database``）；
  缺失只记录日志，不阻塞启动。db 也可由主控显式传入 ``db_path``，
  此时探测到公共门面类 ``Database`` 即以该路径实例化。
* 五个服务槽位由 :class:`~nexus_ai.runtime.registry.ServiceRegistry` 探测装配，
  失败槽位自动 Mock 兜底，因此**任一服务未交付时应用仍可完整启动**。

shutdown 顺序（与启动相反）
--------------------------
1. 停止语音录音（``voice.stop_listening``）；
2. 停止聊天生成（chat 服务暴露的取消/停止方法，协议外方法尽力探测）；
3. 停止 Provider 探活/心跳；
4. 关闭真实服务实例（registry ``close_real_services``，此时 db 仍可用）；
5. 执行注册的 cleanup 钩子（LIFO，因此最早注册的 ``db`` 关闭钩子最后执行）。

``shutdown()`` 幂等：重复调用直接返回；每个钩子的异常都被吞掉并记录，
保证退出路径永远不会因单个组件失败而卡死。
"""
from __future__ import annotations

import importlib
import logging
from pathlib import Path
from typing import Callable

from nexus_ai.runtime.registry import ServiceRegistry
from nexus_ai.runtime.wiring import LazyCharacterProvider, build_repository_kwargs
from nexus_ai.ui.viewmodels.interfaces import Services

logger = logging.getLogger("nexus_ai.runtime")

# 可选前置组件约定：组件名 -> (模块, 工厂)
COMPONENT_CONVENTIONS: dict[str, tuple[str, str]] = {
    "config": ("nexus_ai.config", "create_config"),
    "db": ("nexus_ai.db", "create_database"),
}

# 组件/服务实例暴露的停止与关闭方法候选
_STOP_METHODS = ("stop_listening", "cancel_all_generations", "stop_generation",
                 "stop_heartbeat", "stop_probe")
_CLOSE_METHODS = ("shutdown", "close", "dispose")


class AppLifecycle:
    """应用装配与退出编排。

    Args:
        registry: 自定义 :class:`ServiceRegistry`（测试可注入 probe_overrides）。
        force_mock: registry 未显式给出时，构造 ``ServiceRegistry(force_mock=...)``。
    """

    def __init__(
        self,
        registry: ServiceRegistry | None = None,
        *,
        force_mock: bool = False,
        db_path: str | Path | None = None,
    ) -> None:
        self.registry = registry if registry is not None else ServiceRegistry(
            force_mock=force_mock
        )
        self._db_path = db_path
        self.components: dict[str, object] = {}
        self.services: Services | None = None
        self.state: str = "idle"  # idle / started / shut_down
        self._cleanup_hooks: list[tuple[str, Callable[[], None]]] = []

    # ------------------------------------------------------------------
    # 启动
    # ------------------------------------------------------------------
    def startup(self) -> Services:
        """装配前置组件与服务，返回可注入 UI 的 ``Services``。幂等。"""
        if self.state == "started":
            assert self.services is not None
            return self.services
        if self.state == "shut_down":
            raise RuntimeError("AppLifecycle 已 shutdown，不可再次 startup")

        # 1. 可选前置组件（config / db）——缺失只记录，不阻塞
        for name, (module, factory_name) in COMPONENT_CONVENTIONS.items():
            component = self._try_create_component(name, module, factory_name)
            if component is not None:
                self.components[name] = component
                self.register_cleanup(f"component:{name}", self._make_closer(name, component))
                logger.info("[lifecycle] 前置组件 %s 已就绪", name)
            else:
                logger.info("[lifecycle] 前置组件 %s 不可用，跳过（服务将使用自身兜底）", name)

        # 2. 服务装配（失败槽位自动 Mock 兜底）
        #    把已打开的 Database 注入各服务 → 全应用共用一份连接池，
        #    聊天记录 / 记忆 / 角色真正落库。
        lazy_provider = LazyCharacterProvider()
        db = self.components.get("db")
        extra_kwargs = build_repository_kwargs(db, character_provider=lazy_provider)
        self.services = self.registry.build_services(extra_kwargs=extra_kwargs)
        lazy_provider.bind(
            getattr(self.services, "characters", None),
            getattr(self.services, "memory", None),
        )
        self.state = "started"
        logger.info("[lifecycle] 启动完成：真实服务=%s", self.registry.real_service_slots() or "无（全 Mock）")
        return self.services

    def _try_create_component(self, name: str, module: str, factory_name: str) -> object | None:
        """按约定探测可选组件；任何失败返回 None，绝不抛出。"""
        try:
            module_obj = importlib.import_module(module)
        except ImportError as exc:
            logger.info("[lifecycle] 组件 %s 未找到 %s（%s）", name, module, type(exc).__name__)
            return None

        # 优先：约定工厂 create_xxx()
        factory = getattr(module_obj, factory_name, None)
        if callable(factory):
            try:
                return factory()
            except TypeError:
                pass  # 签名不匹配则走后备路径
            except Exception as exc:  # noqa: BLE001 - 组件构造失败不拖垮启动
                logger.warning("[lifecycle] 组件 %s 构造失败（%s: %s）", name, type(exc).__name__, exc)
                return None

        # 后备：db 且主控显式给了 db_path 时，使用公共门面类 Database
        if name == "db" and self._db_path is not None:
            db_cls = getattr(module_obj, "Database", None)
            if callable(db_cls):
                try:
                    return db_cls(self._db_path)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[lifecycle] 组件 %s 构造失败（%s: %s）", name, type(exc).__name__, exc)
                    return None

        logger.info("[lifecycle] 组件 %s 未提供 %s 工厂，跳过", name, factory_name)
        return None

    @staticmethod
    def _make_closer(name: str, component: object) -> Callable[[], None]:
        """为组件挑一个可用的关闭方法，包装成零参钩子。"""

        def _close() -> None:
            for method_name in _CLOSE_METHODS:
                fn = getattr(component, method_name, None)
                if callable(fn):
                    fn()
                    logger.info("[lifecycle] 组件 %s: %s() 已调用", name, method_name)
                    return
            logger.info("[lifecycle] 组件 %s 未暴露关闭方法，跳过", name)

        return _close

    # ------------------------------------------------------------------
    # cleanup 钩子
    # ------------------------------------------------------------------
    def register_cleanup(self, name: str, fn: Callable[[], None]) -> None:
        """注册退出时执行的清理钩子（LIFO 执行，异常被吞掉并记录）。"""
        self._cleanup_hooks.append((name, fn))

    # ------------------------------------------------------------------
    # 关闭
    # ------------------------------------------------------------------
    def shutdown(self) -> None:
        """按依赖逆序安全关闭一切（幂等，永不抛出）。"""
        if self.state == "shut_down":
            logger.info("[lifecycle] shutdown 跳过（当前状态：%s）", self.state)
            return
        if self.state != "started":
            # 未启动即关闭：无需清理，直接收敛状态
            self.state = "shut_down"
            logger.info("[lifecycle] 未启动即 shutdown，状态收敛为 shut_down")
            return
        assert self.services is not None

        # 1. 停止语音录音
        self._try_stop(self.services.voice, "voice")
        # 2. 停止聊天生成
        self._try_stop(self.services.chat, "chat")
        # 3. 停止 Provider 探活/心跳
        self._try_stop(self.services.providers, "providers")

        # 4. 关闭真实服务实例（db 尚未关闭，服务仍可安全落盘）
        self.registry.close_real_services()

        # 5. cleanup 钩子 LIFO（db/config 关闭钩子注册最早 → 最后执行）
        for name, fn in reversed(self._cleanup_hooks):
            try:
                fn()
            except Exception as exc:  # noqa: BLE001 - 退出路径尽力而为
                logger.warning("[lifecycle] cleanup 钩子 %s 失败（%s: %s）", name, type(exc).__name__, exc)

        self._cleanup_hooks.clear()
        self.components.clear()
        self.state = "shut_down"
        logger.info("[lifecycle] 已安全关闭")

    @staticmethod
    def _try_stop(service: object, slot: str) -> None:
        """对服务做「尽力停止」：探测协议外的停止方法并调用，失败不抛出。"""
        if service is None:
            return
        for method_name in _STOP_METHODS:
            fn = getattr(service, method_name, None)
            if not callable(fn):
                continue
            try:
                fn()
                logger.info("[lifecycle] %s: %s() 已调用", slot, method_name)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[lifecycle] %s: %s() 失败（%s: %s）", slot, method_name, type(exc).__name__, exc)
            return
