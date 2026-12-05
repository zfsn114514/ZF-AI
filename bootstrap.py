"""应用装配层：把各业务 Agent 的实现探测装配成 ``Services``。

职责边界
--------
本模块**只做装配，不做业务**：

1. 解析数据目录、初始化日志、安装异常钩子（:func:`prepare_runtime`）。
2. 逐个槽位探测真实服务实现；探测不到 / 构造失败 / 不满足协议 → 退回 Mock。
3. 返回 UI 入口需要的 ``nexus_ai.ui.viewmodels.interfaces.Services``。

设计要点
--------
* **绝不因业务模块缺失而启动失败**——双击启动永远能出窗口（Mock 兜底）。
* 探测顺序：``nexus_ai.runtime.registry.build_services()``（Agent 08 提供的
  完整装配）→ 各服务工厂函数 → 各服务实现类 → Mock。
* 只按**公开约定**探测（``create_xxx`` 工厂 / ``XxxImpl`` 类），
  不 import 任何实现的内部符号；实现方调整内部结构不会影响本模块。
* 每个槽位的最终来源都写进日志，方便联调时定位"为什么还是 Mock"。

给其他 Agent 的契约
------------------
只要你的模块提供下列**任一**符号，就会被自动接入（无需改本文件）：

====================  ==========================================  =====================
槽位                  工厂函数（推荐）                            实现类（备选）
====================  ==========================================  =====================
``characters``        ``nexus_ai.services.characters.create_character_service``      ``...service.CharacterServiceImpl``
``chat``              ``nexus_ai.services.chat.create_chat_service``               ``...service.ChatServiceImpl``
``providers``         ``nexus_ai.services.providers.create_provider_service``      ``...service.ProviderServiceImpl``
``settings``          ``nexus_ai.services.settings.create_settings_service``       ``...service.SettingsServiceImpl``
``voice``             ``nexus_ai.services.voice.create_voice_service``             ``...service.VoiceServiceImpl``
====================  ==========================================  =====================

工厂函数应支持**无参调用**（内部自行决定用 SQLite 还是内存仓库）。
"""
from __future__ import annotations

import functools
import importlib
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

# --------------------------------------------------------------------------
# src 布局兼容：未执行 pip install -e . 时，直接 `python main.py` 也能导入
# --------------------------------------------------------------------------
_ROOT = Path(__file__).resolve().parent
_SRC = _ROOT / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    try:  # 已安装（或 PYTHONPATH 已包含）时不重复插队
        import nexus_ai  # noqa: F401
    except ModuleNotFoundError:
        sys.path.insert(0, str(_SRC))

from nexus_ai.core.config import AppPaths, ensure_dirs, get_app_paths  # noqa: E402
from nexus_ai.core.logging import (  # noqa: E402
    get_logger,
    install_excepthook,
    setup_logging,
)
from nexus_ai.runtime.registry import SLOT_CONVENTIONS  # noqa: E402
from nexus_ai.runtime.wiring import (  # noqa: E402
    LazyCharacterProvider,
    build_repository_kwargs,
    make_defaults_resolver,
)
from nexus_ai.ui.viewmodels.interfaces import (  # noqa: E402
    CharacterService,
    ChatService,
    MemoryService,
    ProviderService,
    Services,
    SettingsService,
    VoiceService,
)

__all__ = [
    "SlotSpec",
    "SLOTS",
    "prepare_runtime",
    "build_services",
    "shutdown_services",
    "describe_services",
    "close_database_singletons",
]

log = get_logger("nexus_ai.bootstrap")

#: 槽位 → Mock 类名（来自 ``nexus_ai.ui.viewmodels.mocks``）
_MOCK_CLASSES = {
    "characters": "MockCharacterService",
    "chat": "MockChatService",
    "providers": "MockProviderService",
    "settings": "MockSettingsService",
    "voice": "MockVoiceService",
    "memory": "MockMemoryService",
    "relationship": "MockRelationshipService",
    "journal": "MockJournalService",
    "simulation": "MockSimulationService",
    "persona": "MockPersonaService",
    "router": "MockModelRouter",
}


@dataclass(frozen=True, slots=True)
class SlotSpec:
    """一个服务槽位的探测规则。"""

    name: str
    protocol: type | None
    candidates: tuple[tuple[str, str], ...]
    """按优先级排列的 ``(模块路径, 属性名)`` 候选；属性可以是工厂函数或实现类。"""


def _slots_from_registry() -> tuple[SlotSpec, ...]:
    """从 ``runtime.registry`` 的槽位约定生成探测规则（单一事实源）。

    ``protocol`` 为 None 表示该槽位的 UI 协议尚未由 Agent 09 交付
    （relationship / journal / simulation / persona / router），
    此时只校验「构造成功」，并在装配报告里标注待补协议。
    """
    return tuple(
        SlotSpec(
            name=convention.slot,
            protocol=convention.protocol,
            candidates=convention.candidates,
        )
        for convention in SLOT_CONVENTIONS.values()
    )


SLOTS: tuple[SlotSpec, ...] = _slots_from_registry()



# ---------------------------------------------------------------------------
# 运行时环境
# ---------------------------------------------------------------------------

def prepare_runtime(
    *,
    log_level: int | str = "INFO",
    data_dir: str | Path | None = None,
) -> AppPaths:
    """准备进程级运行环境：建目录 → 配日志 → 装异常钩子。

    幂等，可被 ``main.py`` 与测试重复调用。

    Returns:
        解析后的 :class:`~nexus_ai.core.config.AppPaths`。
    """
    paths = ensure_dirs(get_app_paths(data_dir))
    setup_logging(log_level, paths=paths)
    install_excepthook()
    log.debug("运行环境就绪：%s", paths.data_dir)
    return paths


# ---------------------------------------------------------------------------
# 探测与装配
# ---------------------------------------------------------------------------

def _is_missing_module(exc: ModuleNotFoundError, module_name: str) -> bool:
    """区分「尚未实现」与「已实现但第三方依赖缺失」。

    * **尚未实现**（debug 级，静默跳过）：缺的模块是目标模块的祖先
      （``nexus_ai.services`` 还没有），或与本模块同属 ``nexus_ai`` 包的兄弟模块
      （并行开发中写了一半的 ``services/providers/client.py``）。
    * **依赖缺失**（warning 级，需要人修）：缺的是第三方库
      （``httpx``、``sounddevice`` 等），说明代码写了但环境没装。
    """
    missing = exc.name or ""
    if not missing:
        return False
    if missing == module_name or module_name.startswith(missing + "."):
        return True
    # 同一个产品包内的兄弟模块：属实现进度问题，不是环境问题
    return module_name.startswith("nexus_ai.") and missing.startswith("nexus_ai.")


def _import_module(module_name: str) -> tuple[Any | None, str]:
    """导入模块。

    Returns:
        ``(module, reason)``；失败时 ``module is None``，``reason`` 说明原因。
    """
    try:
        return importlib.import_module(module_name), ""
    except ModuleNotFoundError as exc:
        if _is_missing_module(exc, module_name):
            log.debug("模块 %s 尚未实现（缺 %s）", module_name, exc.name)
            return None, "not-implemented"
        log.warning(
            "模块 %s 存在但依赖缺失（%s），该服务将使用 Mock",
            module_name,
            exc.name,
        )
        return None, f"missing-dependency:{exc.name}"
    except Exception as exc:  # noqa: BLE001 - 任何导入期异常都不应让启动失败
        log.warning("导入 %s 失败：%s: %s", module_name, type(exc).__name__, exc)
        return None, f"import-error:{type(exc).__name__}"


_import_cache: dict[str, tuple[Any | None, str]] = {}


def _import_module_cached(module_name: str) -> tuple[Any | None, str]:
    """同一轮装配内复用导入结果，避免多个候选重复导入/重复告警。"""
    if module_name not in _import_cache:
        _import_cache[module_name] = _import_module(module_name)
    return _import_cache[module_name]


def _instantiate(target: Any, description: str) -> tuple[Any | None, str]:
    """调用工厂函数 / 实例化实现类，捕获一切异常。"""
    try:
        return target(), ""
    except Exception as exc:  # noqa: BLE001 - 构造失败退回 Mock，保证能启动
        log.warning(
            "构造 %s 失败：%s: %s —— 该槽位退回 Mock",
            description,
            type(exc).__name__,
            exc,
        )
        return None, f"construct-error:{type(exc).__name__}"


def _protocol_ok(obj: Any, protocol: type) -> bool:
    """用 runtime_checkable 协议校验实现是否满足接口契约。"""
    try:
        return isinstance(obj, protocol)
    except TypeError:  # 协议含非方法成员时无法 isinstance，跳过校验
        return True


def _resolve_slot(spec: SlotSpec) -> tuple[Any | None, str]:
    """按候选顺序探测单个槽位。

    Returns:
        ``(instance, source)``；``instance is None`` 表示需要 Mock 兜底，
        ``source`` 说明原因（用于日志与装配报告）。
    """
    reasons: list[str] = []
    for module_name, attr in spec.candidates:
        module, reason = _import_module_cached(module_name)
        if module is None:
            if reason not in reasons:
                reasons.append(reason)
            continue
        target = getattr(module, attr, None)
        if target is None:
            marker = f"{module_name}.{attr}:absent"
            if marker not in reasons:
                reasons.append(marker)
            continue
        description = f"{module_name}.{attr}"
        instance, reason = _instantiate(target, description)
        if instance is None:
            if reason not in reasons:
                reasons.append(reason)
            continue
        if not _protocol_ok(instance, spec.protocol):
            log.warning(
                "%s 不满足 %s 协议，该槽位退回 Mock（请实现方核对方法签名）",
                description,
                spec.protocol.__name__,
            )
            reasons.append(f"{description}:protocol-mismatch")
            continue
        return instance, f"real:{description}"
    return None, "|".join(reasons) if reasons else "absent"


def _make_mock(slot_name: str) -> Any | None:
    """构造 Mock 兜底实例。"""
    class_name = _MOCK_CLASSES.get(slot_name)
    if class_name is None:
        return None
    module, reason = _import_module_cached("nexus_ai.ui.viewmodels.mocks")
    if module is None:
        log.error("Mock 模块不可用（%s），槽位 %s 将为空", reason, slot_name)
        return None
    mock_cls = getattr(module, class_name, None)
    if mock_cls is None:
        log.error("Mock 类 %s 不存在，槽位 %s 将为空", class_name, slot_name)
        return None
    instance, reason = _instantiate(mock_cls, f"mocks.{class_name}")
    if instance is None:
        log.error("构造 Mock %s 失败（%s），槽位 %s 将为空", class_name, reason, slot_name)
    return instance


def _try_registry(
    *,
    extra_kwargs: dict[str, dict[str, Any]] | None = None,
    report: dict[str, str] | None = None,
) -> Services | None:
    """优先使用 Agent 08 的 ``runtime.registry``（若已实现）。"""
    module, _reason = _import_module_cached("nexus_ai.runtime.registry")
    if module is None:
        return None
    factory = getattr(module, "build_services", None)
    if factory is None:
        log.debug("nexus_ai.runtime.registry 未暴露 build_services()，跳过")
        return None
    # 逐级降参：先给全量参数，不认就退到只给 report，再退到零参。
    # （第三方 registry 实现可能只接受零参调用。）
    attempts: list[dict[str, Any]] = []
    full: dict[str, Any] = {}
    mocks, _ = _import_module_cached("nexus_ai.ui.viewmodels.mocks")
    # 约定表必须从**已经拿到的模块对象**上取，不能写
    # ``from nexus_ai.runtime.registry import SLOT_CONVENTIONS``：
    # 第三方 / 测试替身的 registry 实现未必暴露这个名字，硬导入会直接
    # 抛 ImportError，把启动整个带崩（而且错误信息指向一个"存在"的模块，
    # 极难排查）。
    conventions = getattr(module, "SLOT_CONVENTIONS", None)
    if mocks is not None and isinstance(conventions, dict) and conventions:
        full["mock_factories"] = {
            slot: getattr(mocks, convention.mock)
            for slot, convention in conventions.items()
            if getattr(mocks, convention.mock, None) is not None
        }
    if report is not None:
        full["report"] = report
    if extra_kwargs:
        full["extra_kwargs"] = extra_kwargs
    attempts.append(full)
    if "extra_kwargs" in full:
        attempts.append({k: v for k, v in full.items() if k != "extra_kwargs"})
    if full:
        attempts.append({})

    result = None
    for kwargs in attempts:
        try:
            result = factory(**kwargs)
        except TypeError as exc:
            if "unexpected keyword argument" not in str(exc):
                log.warning(
                    "nexus_ai.runtime.registry.build_services() 调用失败：%s: %s",
                    type(exc).__name__,
                    exc,
                )
                break
            # 参数不被接受 → 换更少参数的调用方式再试
            continue
        except Exception as exc:  # noqa: BLE001 - registry 异常不得拖垮启动
            log.warning(
                "nexus_ai.runtime.registry.build_services() 调用失败：%s: %s",
                type(exc).__name__,
                exc,
            )
            break
        else:
            break
    if not isinstance(result, Services):
        log.warning(
            "runtime.registry.build_services() 未返回 Services（%s），忽略其装配结果",
            type(result).__name__ if result is not None else "构造失败",
        )
        return None
    log.debug("已从 runtime.registry 取得基础 Services")
    return result


# ---------------------------------------------------------------------------
# 数据库单例与依赖注入
# ---------------------------------------------------------------------------

#: 已打开的 Database 实例（退出时统一 close）
_OPEN_DATABASES: list[Any] = []


@functools.lru_cache(maxsize=4)
def _database_singleton(db_path: str) -> Any:
    """同一路径只开一份 ``Database``（多槽位共享连接池，避免重复开库）。"""
    from nexus_ai.db import Database

    db = Database(db_path)
    _OPEN_DATABASES.append(db)
    log.debug("数据库已打开：%s", db_path)
    return db


def close_database_singletons() -> None:
    """关闭全部数据库单例并清空缓存（幂等，异常不外泄）。"""
    while _OPEN_DATABASES:
        db = _OPEN_DATABASES.pop()
        try:
            db.close()
        except Exception as exc:  # noqa: BLE001 - 退出路径不得抛异常
            log.warning("关闭数据库失败：%s: %s", type(exc).__name__, exc)
    _database_singleton.cache_clear()


def _build_extra_kwargs(
    data_dir: str | Path | None,
    lazy_provider: LazyCharacterProvider,
) -> dict[str, dict[str, Any]]:
    """构造按槽位注入的构造参数（把持久层仓储注入服务）。

    * ``chat``      —— 注入 SQLite 消息仓储（P0-2：聊天记录必须落库）
      与记忆感知的角色提供器（记忆进入 prompt）。
    * ``memory``    —— 注入 SQLite 记忆仓储（与聊天共用同一连接池）。
    * ``providers`` —— 注入 SQLite Provider 仓储（配置持久化）。
    * ``characters``—— 注入 SQLite 角色仓储（与 Agent 01 的落库修复等效，
      但复用同一份 Database，避免第二份连接池）。

    数据库不可用时返回空字典——各服务自行兜底（内存仓库）。
    """
    extra: dict[str, dict[str, Any]] = {}
    try:
        paths = get_app_paths(data_dir)
        db = _database_singleton(str(paths.db_path))
    except Exception as exc:  # noqa: BLE001 - 数据库不可用不阻塞启动
        log.warning(
            "数据库不可用（%s: %s）—— 聊天记录 / 角色将退回内存仓库",
            type(exc).__name__,
            exc,
        )
        return extra

    return build_repository_kwargs(db, character_provider=lazy_provider)


def build_services(
    *,
    force_mock: bool = False,
    report: dict[str, str] | None = None,
    use_registry: bool = True,
    data_dir: str | Path | None = None,
) -> Services:
    """装配 ``Services`` 并返回（**永不抛异常**）。

    Args:
        force_mock: 忽略所有真实实现，全部使用 Mock（``--mock`` 启动参数 /
            UI 开发预览 / 故障隔离用）。
        report: 可选输出字典，按槽位写入来源说明，例如
            ``{"characters": "real:nexus_ai.services.characters.create_character_service"}``。
        use_registry: 是否优先采用 ``nexus_ai.runtime.registry`` 的装配结果。
        data_dir: 数据目录（决定 db / settings 的落盘位置），默认由
            ``core.config.get_app_paths()`` 解析。

    Returns:
        各槽位尽可能为真实实现的 :class:`Services`；缺失槽位保持 None
        并在装配报告中标注。
    """
    services = Services()
    # 每轮装配重新探测（并行开发期模块状态会变；测试也会替换 sys.modules）
    _import_cache.clear()

    lazy_provider = LazyCharacterProvider()

    if not force_mock and use_registry:
        extra_kwargs = _build_extra_kwargs(data_dir, lazy_provider)
        from_registry = _try_registry(extra_kwargs=extra_kwargs, report=report)
        if from_registry is not None:
            services = from_registry
        # 角色 / 记忆服务就绪后绑定角色提供器（记忆因此进入 prompt）
        lazy_provider.bind(
            getattr(services, "characters", None), getattr(services, "memory", None)
        )

    for spec in SLOTS:
        current = getattr(services, spec.name, None)
        if current is not None:
            log.debug("槽位 %-12s ← runtime.registry", spec.name)
            if report is not None:
                report.setdefault(spec.name, "registry")
            continue
        if force_mock:
            instance, source = None, "force-mock"
        else:
            instance, source = _resolve_slot(spec)
        if instance is None:
            instance = _make_mock(spec.name)
            label = "mock" if instance is not None else "missing"
            if report is not None:
                report[spec.name] = f"{label}（{source}）"
            level = log.info if instance is not None else log.error
            level("装配 slot=%s source=%s detail=%s", spec.name, label, source)
        else:
            if report is not None:
                report[spec.name] = source
            log.info(
                "装配 slot=%s source=real detail=%s",
                spec.name,
                source.removeprefix("real:"),
            )
        setattr(services, spec.name, instance)

    missing = [s.name for s in SLOTS if getattr(services, s.name, None) is None]
    if missing:
        log.error("以下槽位无任何实现（含 Mock）：%s —— 相关功能不可用", missing)
    else:
        log.debug("服务装配完成：%s", describe_services(services, report))

    _wire_cross_slot_dependencies(services)
    _auto_configure_local_provider(services)
    return services


#: 自动接入本地模型服务的后台线程（供测试与收尾逻辑观察）。
_auto_provider_thread: threading.Thread | None = None


def _auto_configure_local_provider(services: Services) -> None:
    """启动后**后台**探测本地模型服务，没有 Provider 时自动接上一个。

    场景：用户已经在跑 LM Studio / Ollama，但软件里一个 Provider 都没配——
    这时每次发消息只会得到"尚未配置模型服务"，看起来就是"什么都干不了"。
    这里在装配完成后到回环地址探一圈，探到就写一条启用中的 Provider 配置。

    * **后台线程**执行：探测有网络超时，绝不能拖慢窗口显示；
    * 已有启用中的 Provider 时**不动**用户配置；
    * 任何失败都只是"没接上"，不影响启动。

    为什么线程是**非守护**的
    ----------------------
    守护线程在解释器收尾时会被直接放弃——如果它此刻正卡在
    ``socket.connect`` 里，CPython 3.14 会先清空模块状态再让线程继续，
    实测触发 ``Windows fatal exception: access violation``。
    非守护线程会在模块清理**之前**被 join，配合
    :func:`_stop_background_probes` 的提前停机信号，退出过程是干净的。
    """
    providers = getattr(services, "providers", None)
    auto = getattr(providers, "auto_configure_local", None)
    if not callable(auto):
        return  # Mock 或未实现该能力的 Provider 服务

    def _worker() -> None:
        try:
            auto()
        except Exception as exc:  # noqa: BLE001 - 探测失败不影响启动
            log.warning("自动接入本地模型服务失败：%s: %s", type(exc).__name__, exc)

    global _auto_provider_thread
    thread = threading.Thread(
        target=_worker, daemon=False, name="nexus-auto-local-provider"
    )
    _auto_provider_thread = thread
    thread.start()


def wait_for_auto_provider(timeout: float = 20.0) -> bool:
    """等待后台"自动接入本地模型服务"完成。

    CLI 自检（``--ask``）在进程刚起来的瞬间就要发消息，这时后台探测
    往往还没跑完——不等就会得到"尚未配置模型服务"。

    Returns:
        ``True`` 表示探测已经结束（无论有没有接上）。
    """
    thread = _auto_provider_thread
    if thread is None:
        return True
    thread.join(timeout)
    if thread.is_alive():
        log.warning("等待自动接入本地模型服务超时（%.1f 秒）", timeout)
        return False
    return True


def _stop_background_probes() -> None:
    """解释器收尾前停止后台探测。

    用 :func:`threading._register_atexit` 注册（而不是 ``atexit``）：
    它在**非守护线程被 join 之前**执行，所以后台探测线程能立刻看到
    停机信号并尽快返回，退出不会被端口扫描拖住。
    """
    try:
        from nexus_ai.services.providers.discovery import shutdown_discovery
    except Exception:  # noqa: BLE001 - 收尾钩子不允许抛异常
        return
    shutdown_discovery()


def stop_background_probes(timeout: float = 3.0) -> None:
    """停止并等待后台探测线程结束。

    与 :func:`_stop_background_probes` 的区别：那个只**置位**停机信号
    （供解释器收尾钩子用），这个还会**等待线程真正结束**，
    因此调用方返回后可以安全地断言"没有残留的非守护线程"。

    ``shutdown_services()`` 会调用它，所以正常退出路径不会留下悬空线程。
    """
    global _auto_provider_thread
    _stop_background_probes()
    thread = _auto_provider_thread
    if thread is not None and thread.is_alive():
        thread.join(timeout)
        if thread.is_alive():
            log.warning("后台本地服务探测线程未能在 %.1f 秒内结束", timeout)
    _auto_provider_thread = None
    try:
        from nexus_ai.services.providers.discovery import (
            resume_discovery,
            shutdown_scan_executor,
        )
    except Exception:  # noqa: BLE001 - 收尾路径不得抛异常
        return
    shutdown_scan_executor()
    # 停机信号是全局的：这里恢复它，进程若还要继续运行（测试里重新装配
    # 服务、用户手动重试连接）探测能力仍然可用。
    resume_discovery()


if hasattr(threading, "_register_atexit"):
    threading._register_atexit(_stop_background_probes)
else:  # pragma: no cover - 老版本 Python 兜底
    import atexit

    atexit.register(_stop_background_probes)


def _wire_cross_slot_dependencies(services: Services) -> None:
    """装配完成后接线：让聊天链路用上记忆 / 关系 / 人格，以及模型配置解析。

    这些服务彼此**并列**（聊天不拥有记忆，记忆也不拥有聊天），
    只有全部装配完成才彼此可知，因此采用「先装配、后接线」。
    """
    chat = getattr(services, "chat", None)
    attach = getattr(chat, "attach_context_services", None)
    if callable(attach):
        try:
            attach(
                memory_service=getattr(services, "memory", None),
                relationship_service=getattr(services, "relationship", None),
                persona_compiler=getattr(services, "persona", None),
                settings=getattr(services, "settings", None),
                journal_service=getattr(services, "journal", None),
                simulation_service=getattr(services, "simulation", None),
            )
        except Exception as exc:  # noqa: BLE001 - 接线失败不得拖垮启动
            log.warning("聊天服务跨槽位接线失败（%s: %s）", type(exc).__name__, exc)

    # 朗读引擎：语音服务需要读设置才知道该用本机引擎还是用户的语音模型
    voice = getattr(services, "voice", None)
    attach_voice_settings = getattr(voice, "attach_settings", None)
    if callable(attach_voice_settings) and getattr(services, "settings", None) is not None:
        try:
            attach_voice_settings(getattr(services, "settings", None))
        except Exception as exc:  # noqa: BLE001 - 语音配置失败不该拖垮启动
            log.warning("语音服务接入设置失败（%s: %s）", type(exc).__name__, exc)

    # 联网搜索：搜索服务是独立槽位，装配完成后才接线给聊天链路
    attach_search = getattr(chat, "attach_search_service", None)
    if callable(attach_search):
        try:
            from nexus_ai.services.search import create_search_service

            attach_search(create_search_service())
        except Exception as exc:  # noqa: BLE001 - 搜索不可用不该拖垮启动
            log.warning("联网搜索服务接线失败（%s: %s）", type(exc).__name__, exc)

    # 模型请求参数：角色绑定 → Provider 默认模型。
    # 不接这一步，聊天请求的 base_url 永远是空的——配了 LM Studio 也发不出去。
    attach_resolver = getattr(chat, "attach_defaults_resolver", None)
    providers = getattr(services, "providers", None)
    router = getattr(services, "router", None)
    resolver = None
    if providers is not None and router is not None:
        try:
            resolver = make_defaults_resolver(
                providers, router, getattr(services, "settings", None)
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("模型配置解析器构造失败（%s: %s）", type(exc).__name__, exc)
    if callable(attach_resolver) and resolver is not None:
        try:
            attach_resolver(resolver)
        except Exception as exc:  # noqa: BLE001
            log.warning("模型配置解析器接线失败（%s: %s）", type(exc).__name__, exc)

    # 日记：模型可写「整篇小作文」，不再逐段拼接聊天摘录。
    # 与聊天共用同一份角色模型配置；模型不可用时服务自动退回模板。
    journal = getattr(services, "journal", None)
    characters = getattr(services, "characters", None)
    attach_essay = getattr(journal, "attach_essay_narrator", None)
    get_character = getattr(characters, "get_character", None)
    if resolver is not None and callable(attach_essay) and callable(get_character):
        try:
            from nexus_ai.services.journal.essay import make_essay_narrator

            attach_essay(make_essay_narrator(get_character, resolver))
            log.info("日记小作文叙述器已接入角色模型")
        except Exception as exc:  # noqa: BLE001
            log.warning("日记小作文叙述器接线失败（%s: %s）", type(exc).__name__, exc)


def describe_services(
    services: Services, report: dict[str, str] | None = None
) -> str:
    """生成一句话装配摘要，用于启动日志。"""
    if report:
        parts = [f"{k}={v}" for k, v in report.items()]
    else:
        parts = []
        for spec in SLOTS:
            obj = getattr(services, spec.name, None)
            parts.append(f"{spec.name}={type(obj).__name__ if obj else 'None'}")
    return ", ".join(parts)


def shutdown_services(services: Services | None) -> None:
    """退出前释放各服务资源（尽力而为，绝不抛异常）。

    按 ``shutdown()`` → ``close()`` → ``stop()`` 的顺序探测可选方法；
    Mock 与未实现清理钩子的服务会被跳过。调用方（``main.py``）在
    ``QApplication.aboutToQuit`` 时调用。

    先停掉后台探测线程：它是非守护线程，不停就会在退出后残留
    （而且可能在解释器收尾时撞上模块状态清理）。
    """
    if services is None:
        return
    try:
        stop_background_probes()
    except Exception as exc:  # noqa: BLE001 - 退出路径不得抛异常
        log.warning("停止后台探测失败：%s: %s", type(exc).__name__, exc)
    for spec in reversed(SLOTS):
        service = getattr(services, spec.name, None)
        if service is None:
            continue
        for method_name in ("shutdown", "close", "stop"):
            method = getattr(service, method_name, None)
            if not callable(method):
                continue
            try:
                method()
                log.debug("已释放 %s（%s.%s）", spec.name, type(service).__name__, method_name)
            except Exception as exc:  # noqa: BLE001 - 退出路径不得抛异常
                log.warning("释放 %s 失败：%s: %s", spec.name, type(exc).__name__, exc)
            break
    # 数据库连接池在所有服务释放后统一关闭
    close_database_singletons()
