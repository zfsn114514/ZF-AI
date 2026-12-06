"""服务 ↔ 持久层的接线（装配层专用）。

职责
----
把**同一个** ``Database`` 实例里的仓库适配成各业务服务期望的协议，
作为 ``extra_kwargs`` 注入到对应槽位。

为什么需要这一层
----------------
1. **单连接池**：各服务若各自 ``Database(path)``，同一个库会被打开多次，
   各自持有连接池——写入与读取可能落在不同的库文件副本上（Windows 上
   还会出现文件锁冲突）。
2. **协议翻译**：持久层的仓库方法名与业务层不一致（见 :mod:`adapters`），
   由适配层统一处理，业务层无需知道 SQLite 的存在。

本模块只做装配，**不含任何业务逻辑**；任何一步失败都只是少注入一个槽位，
绝不抛异常。
"""
from __future__ import annotations

import logging
from typing import Any, Callable

from nexus_ai.runtime.adapters import (
    SqliteCharacterRepositoryAdapter,
    SqliteChatRepositoryAdapter,
    SqliteProviderRepositoryAdapter,
)

logger = logging.getLogger("nexus_ai.runtime")

__all__ = ["build_repository_kwargs", "LazyCharacterProvider", "make_defaults_resolver"]


class LazyCharacterProvider:
    """延迟绑定的「角色提供器」。

    聊天服务在 ``send_message`` 时才调用它取角色档案，此时角色与记忆服务
    均已装配完毕，因此装配顺序不影响记忆注入。
    """

    def __init__(self) -> None:
        self._characters: Any = None
        self._memory: Any = None
        self._provider: Callable[[str], Any | None] | None = None

    def bind(self, characters: Any, memory: Any) -> None:
        self._characters = characters
        self._memory = memory
        self._provider = None

    def __call__(self, character_id: str) -> Any | None:
        if self._provider is None:
            if self._characters is None:
                return None
            from nexus_ai.runtime.adapters import make_memory_aware_character_provider

            self._provider = make_memory_aware_character_provider(
                self._characters, self._memory
            )
        return self._provider(character_id)


def build_repository_kwargs(
    db: Any,
    *,
    character_provider: Callable[[str], Any | None] | None = None,
) -> dict[str, dict[str, Any]]:
    """把 ``db`` 的仓库适配成按槽位组织的构造参数。

    Args:
        db: 已打开的 ``Database``（或任何暴露同名仓库属性的对象）。
        character_provider: 注入给聊天服务的角色提供器（延迟绑定）。

    Returns:
        ``{槽位名: {构造参数: 值}}``；某个槽位接不上时该键**不存在**
        （服务会自行兜底到内存仓库）。
    """
    extra: dict[str, dict[str, Any]] = {}
    if db is None:
        return extra

    # chat：消息仓储（聊天记录必须落库）+ 记忆感知的角色提供器
    #       + 群聊仓储（网页层据此建群聊服务，共用同一连接池）
    try:
        from nexus_ai.db.repositories import SQLiteGroupChatRepository

        chat_kwargs: dict[str, Any] = {
            "repository": SqliteChatRepositoryAdapter(db.messages, db.connections),
            "character_provider": character_provider,
        }
        groups = getattr(db, "groups", None)
        chat_kwargs["group_repository"] = (
            groups if groups is not None else SQLiteGroupChatRepository(db.connections)
        )
        extra["chat"] = chat_kwargs
    except Exception as exc:  # noqa: BLE001 - 接不上就交回服务自行兜底
        logger.warning("构造聊天仓储适配器失败（%s: %s），聊天将不落库", type(exc).__name__, exc)

    # memory：记忆仓库 + 历史消息来源
    #    缺了 message_source，记忆服务无法从对话里提炼候选（自动记忆提取失效）。
    try:
        memory_kwargs: dict[str, Any] = {"repository": db.memories}
        messages = getattr(db, "messages", None)
        if messages is not None and hasattr(messages, "list_by_character"):
            def _message_source(character_id: str, _repo=messages) -> list:
                return list(_repo.list_by_character(character_id, limit=500, offset=0))

            memory_kwargs["message_source"] = _message_source
        extra["memory"] = memory_kwargs
    except Exception as exc:  # noqa: BLE001
        logger.warning("注入记忆仓储失败（%s: %s）", type(exc).__name__, exc)

    # providers：Provider 配置仓储
    try:
        extra["providers"] = {"repository": SqliteProviderRepositoryAdapter(db.providers)}
    except Exception as exc:  # noqa: BLE001
        logger.warning("注入 Provider 仓储失败（%s: %s）", type(exc).__name__, exc)

    # characters：角色仓库（先做一次读校验，失败则交回服务自行探测）
    try:
        character_adapter = SqliteCharacterRepositoryAdapter(db.characters)
        character_adapter.list_all()
        extra["characters"] = {"repository": character_adapter}
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "注入角色仓储失败（%s: %s）—— 由角色服务自行探测 SQLite", type(exc).__name__, exc
        )

    return extra


def make_defaults_resolver(
    providers_service: Any,
    router: Any,
    settings: Any = None,
) -> Callable[[str], Any]:
    """构造「按角色解析模型请求参数」的解析器。

    解析顺序（与 :class:`~nexus_ai.services.providers.router.ModelRouter` 一致）：
    角色专属绑定 → 第一个启用中的 Provider 的默认模型 → 无（返回 None）。

    Args:
        providers_service: 提供 ``list_providers()`` 的 Provider 服务。
        router: 模型路由器（``resolve(character_id)``）。
        settings: 设置服务。``chat.max_tokens`` / ``chat.temperature``
            这类**全局**设置在这里生效——角色专属绑定仍然优先
            （绑定里的参数是"这个角色专属的预算"，不该被全局设置覆盖）。

    Returns:
        ``resolver(character_id) -> ChatRequestDefaults | None``；
        无法解析时返回 None（调用方据此给出"尚未配置模型服务"的提示）。
    """
    from nexus_ai.services.chat import ChatRequestDefaults
    from nexus_ai.services.chat.client import StreamOptions

    def _global_setting(key: str, default: Any) -> Any:
        if settings is None:
            return default
        getter = getattr(settings, "get", None)
        if not callable(getter):
            return default
        try:
            value = getter(key, default)
        except Exception:  # noqa: BLE001 - 设置读取失败不该让对话失败
            return default
        return default if value is None else value

    def _resolve(character_id: str) -> Any:
        try:
            resolved = router.resolve(character_id)
        except Exception as exc:  # noqa: BLE001 - 解析失败不应让对话崩溃
            logger.warning("解析角色 %s 的模型绑定失败：%s", character_id, exc)
            return None
        if not getattr(resolved, "is_configured", False):
            return None

        try:
            configs = list(providers_service.list_providers())
        except Exception as exc:  # noqa: BLE001
            logger.warning("读取 Provider 列表失败：%s", exc)
            return None

        config = next((c for c in configs if c.id == resolved.provider_id), None)
        if config is None:
            config = next((c for c in configs if getattr(c, "enabled", False)), None)
        if config is None or not getattr(config, "base_url", ""):
            return None

        temperature = float(getattr(resolved, "temperature", 0.7))
        max_tokens = int(getattr(resolved, "max_tokens", 2048))
        if getattr(resolved, "source", "") != "binding":
            # 跟随 Provider 默认模型的角色：全局设置生效
            # （设置页的「单次回复上限」「温度」必须真的影响请求）
            temperature = float(_global_setting("chat.temperature", temperature))
            max_tokens = int(_global_setting("chat.max_tokens", max_tokens))

        # 首字节超时：本地模型冷加载可能要几十秒，必须让设置真正生效
        first_byte_timeout = float(_global_setting("chat.first_byte_timeout", 120.0))
        # 生成总时长 / 思考时长上限 / 重复保护：
        # 这三项是"别让模型无限复读、无限思考"的兜底，0 表示不限。
        reply_timeout = float(_global_setting("chat.reply_timeout", 300))
        thinking_timeout = float(_global_setting("chat.thinking_timeout", 60))
        anti_repeat = bool(_global_setting("chat.anti_repeat", True))
        stream_options = StreamOptions(
            first_byte_timeout=max(5.0, first_byte_timeout),
            total_timeout=reply_timeout if reply_timeout > 0 else None,
            thinking_timeout=thinking_timeout if thinking_timeout > 0 else None,
            anti_repeat=anti_repeat,
        )

        # 联网搜索 / 深度思考：全局开关（绑定到角色专属模型时也生效——
        # 这两个是"模型能力"，不是"角色性格"）
        web_search = bool(_global_setting("chat.web_search", False))
        deep_thinking = bool(_global_setting("chat.deep_thinking", False))
        thinking_effort = str(_global_setting("chat.thinking_effort", "medium") or "medium")

        return ChatRequestDefaults(
            base_url=config.base_url,
            api_key=getattr(config, "api_key", "") or "",
            model_id=resolved.model_id or getattr(config, "model_id", "") or "",
            temperature=temperature,
            max_tokens=max_tokens,
            stream_options=stream_options,
            web_search=web_search,
            deep_thinking=deep_thinking,
            thinking_effort=thinking_effort,
        )

    return _resolve
