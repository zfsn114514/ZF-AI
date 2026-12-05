"""ZF AI 设置服务。

公共入口：

- :func:`create_settings_service` —— 创建 ``SettingsService`` 实现。
  存储后端由 ``core.config.get_app_paths()`` 统一决定数据目录；
  默认使用 JSON 文件后端（``<数据目录>/settings.json``），
  可通过 ``prefer_repository=True`` 或环境变量
  ``NEXUS_AI_SETTINGS_BACKEND=sqlite`` 切换到 Agent 02 的 ``settings_kv`` 仓库。
- :class:`SettingsServiceImpl` —— 服务实现。
- :data:`SCHEMA` / :func:`validate` —— 设置项 Schema（详见 docs/settings_schema.md）。
- :data:`SETTING_GROUPS` —— 供 UI 自动生成分组的元信息（Agent 09 使用）。

用法::

    from nexus_ai.services.settings import create_settings_service

    settings = create_settings_service()
    assert isinstance(settings, SettingsService)  # UI 协议
    settings.set("chat.temperature", 0.9)
    settings.get("chat.temperature")  # 0.9
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from nexus_ai.ui.viewmodels.interfaces import SettingsService

from .schema import (
    SCHEMA,
    UI_CONSUMED_KEYS,
    V02_KEYS,
    QUIET_HOURS_PATTERN,
    SettingField,
    ValidationResult,
    validate,
)
from .service import (
    FLUSH_DEBOUNCE_SECONDS,
    JsonFileBackend,
    RepositoryBackend,
    SettingsServiceImpl,
    default_settings_path,
)

_logger = logging.getLogger(__name__)

__all__ = [
    "SCHEMA",
    "UI_CONSUMED_KEYS",
    "V02_KEYS",
    "QUIET_HOURS_PATTERN",
    "SETTING_GROUPS",
    "SettingField",
    "ValidationResult",
    "validate",
    "JsonFileBackend",
    "RepositoryBackend",
    "SettingsServiceImpl",
    "default_settings_path",
    "FLUSH_DEBOUNCE_SECONDS",
    "create_settings_service",
]


#: 设置项分组元信息：(分组标识, 中文标题, 键元组)。
#: Agent 09 遍历它即可自动生成设置页分组——**新增配置项不需要改 UI 代码**。
SETTING_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("ui", "界面", (
        "ui.theme",
        "ui.language",
    )),
    ("chat", "对话", (
        "chat.temperature",
        "chat.max_tokens",
        "chat.streaming",
        "chat.history_turns",
        "chat.first_byte_timeout",
        "chat.web_search",
        "chat.web_auto_fetch",
        "chat.deep_thinking",
        "chat.thinking_effort",
        "chat.anti_repeat",
        "chat.thinking_timeout",
        "chat.reply_timeout",
        "chat.segment_reply",
        "chat.context_compress",
        "chat.context_compact_chars",
        "chat.context_keep_rounds",
        "chat.context_summary_chars",
    )),
    ("voice", "语音", (
        "voice.mode",
        "voice.asr_backend",
        "voice.enabled",
        "voice.auto_tts",
        "voice.tts_backend",
        "voice.tts_api_base",
        "voice.tts_api_key",
        "voice.tts_model",
        "voice.tts_local_server",
        "voice.tts_voice",
        "voice.tts_rate",
        "voice.tts_volume",
        "voice.asr_language",
    )),
    ("providers", "模型服务", (
        "providers.default_provider_id",
    )),
    ("memory", "记忆", (
        "memory.auto_extract",
        "memory.extract_limit",
        "memory.inject_max_items",
        "memory.inject_budget_tokens",
        "memory.min_importance",
    )),
    ("relationship", "关系", (
        "relationship.enabled",
        "relationship.sensitivity",
    )),
    ("simulation", "虚拟生活", (
        "simulation.enabled",
        "simulation.speed",
        "journal.auto_generate",
    )),
    ("proactive", "主动消息", (
        "proactive.enabled",
        "proactive.max_per_day",
        "proactive.quiet_hours",
        "proactive.idle_minutes",
        "proactive.followup_minutes",
        "proactive.max_nudges",
    )),
    ("web", "网页聊天", (
        "web.enabled",
        "web.port",
        "web.lan",
        "web.token",
    )),
)


def _app_paths(data_dir: str | None = None):
    """取得 core.config 的路径集合（core 未就绪时返回 None）。"""
    try:
        from nexus_ai.core.config import get_app_paths

        return get_app_paths(data_dir)
    except Exception:  # noqa: BLE001 - core 未就绪属于可容忍情况
        return None


def _probe_repository_backend(data_dir: str | None = None) -> RepositoryBackend | None:
    """探测 Agent 02 的 ``settings_kv`` 仓库；未就绪返回 None。

    探测完全基于 duck-typing 且捕获所有导入/实例化异常，
    保证 Agent 02 未交付或 schema 未迁移时零影响。
    """
    paths = _app_paths(data_dir)
    if paths is None:
        return None
    try:
        from nexus_ai.db import Database

        db = Database(paths.db_path)
    except Exception:  # noqa: BLE001 - 数据库不可用/迁移失败
        return None
    repo = getattr(db, "settings", None)
    if repo is None or not hasattr(repo, "set"):
        return None
    return RepositoryBackend(repo, path=paths.db_path, schema=SCHEMA)


def _backend_preference() -> str:
    """后端偏好：'sqlite' 或 'json'（环境变量 > 参数 > 默认 json）。"""
    env = os.environ.get("NEXUS_AI_SETTINGS_BACKEND", "").strip().lower()
    if env in {"sqlite", "db", "repository"}:
        return "sqlite"
    if env in {"json", "file"}:
        return "json"
    return "json"


def create_settings_service(
    *,
    data_dir: str | None = None,
    prefer_repository: bool | None = None,
    **kwargs: Any,
) -> SettingsServiceImpl:
    """创建设置服务。

    :param data_dir: 覆盖数据目录（默认由 ``core.config`` 决定，
        即 ``NEXUS_AI_HOME`` 环境变量或平台默认目录）。
    :param prefer_repository:
        ``None``（默认）→ 跟随环境变量 ``NEXUS_AI_SETTINGS_BACKEND``，
        未设置时使用 JSON 文件后端；
        ``True`` → 优先使用 Agent 02 的 ``settings_kv`` 仓库（不可用时回退 JSON）；
        ``False`` → 强制 JSON 文件后端。

    默认用 JSON 的原因：V0.1 起设置就存在 ``settings.json`` 里，
    静默切换到 SQLite 会让老用户配置"消失"；需要时可显式开启仓库后端。
    """
    if prefer_repository is None:
        prefer_repository = _backend_preference() == "sqlite"

    backend = None
    if prefer_repository:
        backend = _probe_repository_backend(data_dir)
        if backend is not None:
            _logger.info("设置服务：使用 Agent 02 settings_kv 仓库后端")

    if backend is None:
        if data_dir:
            paths = _app_paths(data_dir)
            settings_path = (
                getattr(paths, "settings_path", None)
                if paths is not None
                else None
            ) or (Path(data_dir) / "settings.json")
        else:
            # default_settings_path()：core.config 统一决定 + 老变量兼容
            settings_path = default_settings_path()
        backend = JsonFileBackend(settings_path)
        _logger.info("设置服务：使用 JSON 文件后端（%s）", settings_path)
    return SettingsServiceImpl(backend, **kwargs)

