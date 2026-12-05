"""设置项 Schema：每个键的类型、默认值、取值范围、中文描述与重启要求。

V0.2 变更
---------
- 新增 14 个配置项（记忆 / 关系 / 虚拟生活 / 主动消息 / 对话上下文）。
- ``SettingField`` 增加 ``label``（UI 直接展示的中文名）与 ``pattern``
  （字符串格式校验）。
- ``validate()`` 行为补强（**不再抛异常给 UI**，一律"钳制 + 回默认值"）：
  - int / float 越界 → 钳制到区间，并在 ``reason`` 中给出提示；
  - bool 传入 ``0/1/"true"/"false"`` 等 → 归一化为 ``True/False``；
  - str 命中 ``pattern`` 且不匹配（如 ``proactive.quiet_hours``）→ 回默认值；
  - 类型完全不匹配 → 回默认值，并在 ``reason`` 中说明；
  - 未知键 → 允许写入，由调用方打 WARNING（老版本兼容）。

校验策略一览
------------
======================  ==========================================
情况                    行为
======================  ==========================================
数值越界                 钳制到 ``[minimum, maximum]``，附提示
bool 传入 0/1/"true"      归一化为 True/False
字符串格式非法            回默认值（附提示）
类型完全不匹配            回默认值（附提示）
枚举外取值                回默认值（附提示）
未知键                    允许写入 + WARNING
``set(key, None)``        恢复该键默认值
======================  ==========================================
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Iterable

_logger = logging.getLogger(__name__)

#: 免打扰时段格式：HH:MM-HH:MM
QUIET_HOURS_PATTERN = r"^\d{2}:\d{2}-\d{2}:\d{2}$"

#: bool 键接受的等价写法
_TRUE_STRINGS = {"true", "yes", "on", "1"}
_FALSE_STRINGS = {"false", "no", "off", "0"}


@dataclass(frozen=True)
class SettingField:
    """单个设置项的元数据。"""

    key: str
    type: type | tuple[type, ...]
    default: Any
    description: str
    label: str = ""
    choices: tuple[Any, ...] | None = None
    #: 选项值的展示文案：``(值, 中文标签)``；未提供时 UI 直接显示值。
    choice_labels: tuple[tuple[Any, str], ...] | None = None
    minimum: float | None = None
    maximum: float | None = None
    pattern: str | None = None
    requires_restart: bool = False


@dataclass(frozen=True)
class ValidationResult:
    """``validate()`` 的结果。

    - ``ok``：True 表示值可用（可能被钳制/归一化/回退为默认值）。
    - ``value``：最终应写入的值。
    - ``reason``：给用户看的提示（未发生任何修正时为空串）。
    - ``unknown``：True 表示该键未注册（允许写入，但需要 WARNING）。
    - ``coerced``：True 表示发生了钳制/归一化/回退。
    """

    ok: bool
    value: Any
    reason: str = ""
    key: str = ""
    unknown: bool = False
    coerced: bool = False


# ---------------------------------------------------------------------------
# Schema 定义
# V0.1 的 6 个 UI 消费键默认值不变（UI 与测试在依赖），仅补充 label。
# ---------------------------------------------------------------------------
SCHEMA: dict[str, SettingField] = {
    f.key: f
    for f in (
        # ---- UI ----
        SettingField(
            key="ui.theme",
            type=str,
            default="dark",
            label="主题",
            description="界面主题",
            choices=("dark", "light"),
            requires_restart=False,
        ),
        SettingField(
            key="ui.language",
            type=str,
            default="zh-CN",
            label="界面语言",
            description="界面语言",
            choices=("zh-CN", "en-US"),
            requires_restart=True,
        ),
        # ---- 聊天 ----
        SettingField(
            key="chat.temperature",
            type=float,
            default=0.7,
            label="采样温度",
            description="采样温度，越高越发散",
            minimum=0.0,
            maximum=2.0,
            requires_restart=False,
        ),
        SettingField(
            key="chat.max_tokens",
            type=int,
            default=2048,
            label="最大 token 数",
            description="单次回复最大 token 数",
            minimum=1,
            maximum=131072,
            requires_restart=False,
        ),
        SettingField(
            key="chat.streaming",
            type=bool,
            default=True,
            label="流式输出",
            description="是否流式输出回复",
            requires_restart=False,
        ),
        SettingField(
            key="chat.first_byte_timeout",
            type=int,
            default=120,
            label="首字节超时（秒）",
            description=(
                "等待模型返回第一个字的超时时间。本地模型首次请求需要加载权重，"
                "建议不低于 120 秒"
            ),
            minimum=10,
            maximum=600,
            requires_restart=False,
        ),
        SettingField(
            key="chat.web_search",
            type=bool,
            default=False,
            label="联网搜索",
            description=(
                "模型可先搜索互联网、再打开网页正文，用实时资料回答"
                "（需要模型支持工具调用；直接贴网址也会自动读取）"
            ),
            requires_restart=False,
        ),
        SettingField(
            key="chat.web_auto_fetch",
            type=bool,
            default=True,
            label="搜索后自动读网页",
            description=(
                "搜索完成后自动打开排在第一位的网页读正文（多数模型不会主动读）；"
                "关闭后只使用标题和摘要"
            ),
            requires_restart=False,
        ),
        SettingField(
            key="chat.deep_thinking",
            type=bool,
            default=False,
            label="深度思考",
            description="让模型先推理再作答（需要模型支持思考模式，如 DeepSeek-R1 / Qwen3）",
            requires_restart=False,
        ),
        SettingField(
            key="chat.thinking_effort",
            type=str,
            default="medium",
            label="思考强度",
            description="深度思考时的推理投入程度",
            choices=("low", "medium", "high"),
            requires_restart=False,
        ),
        SettingField(
            key="chat.anti_repeat",
            type=bool,
            default=True,
            label="重复保护",
            description=(
                "检测模型的复读式输出（同一段内容连续重复）并自动截断，"
                "避免一条回复里反复出现同一段话"
            ),
            requires_restart=False,
        ),
        SettingField(
            key="chat.thinking_timeout",
            type=int,
            default=60,
            label="思考时长上限（秒）",
            description=(
                "深度思考只想不答超过该时长就中止并直接作答；0 表示不限"
            ),
            minimum=0,
            maximum=600,
            requires_restart=False,
        ),
        SettingField(
            key="chat.reply_timeout",
            type=int,
            default=300,
            label="单次生成总时长上限（秒）",
            description="一次回复最多生成多久，防止模型无限输出；0 表示不限",
            minimum=0,
            maximum=1800,
            requires_restart=False,
        ),
        # ---- 语音 ----
        SettingField(
            key="voice.mode",
            type=str,
            default="s2s",
            label="语音模式",
            description=(
                "s2s=Speech to Speech，连续通话，边说边答，可随时插话；"
                "turn=轮流对话，说完一句自动停下，回复完再继续听"
            ),
            choices=("s2s", "turn"),
            choice_labels=(
                ("s2s", "Speech to Speech（连续通话，可插话）"),
                ("turn", "轮流对话（一句一答，回复后再听）"),
            ),
            requires_restart=False,
        ),
        SettingField(
            key="voice.asr_backend",
            type=str,
            default="paraformer",
            label="语音识别模型",
            description=(
                "paraformer=Streaming Paraformer Bilingual，中英双语、流式最快（推荐）；"
                "vosk=体积小、启动快；whisper=准确率优先但 CPU 较慢"
            ),
            choices=("paraformer", "vosk", "whisper"),
            choice_labels=(
                ("paraformer", "Streaming Paraformer Bilingual（推荐）"),
                ("vosk", "Vosk 小模型（体积小）"),
                ("whisper", "Faster Whisper（准确率优先）"),
            ),
            requires_restart=False,
        ),
        SettingField(
            key="voice.enabled",
            type=bool,
            default=True,
            label="启用语音",
            description="是否启用语音功能",
            requires_restart=False,
        ),
        SettingField(
            key="voice.auto_tts",
            type=bool,
            default=True,
            label="自动朗读",
            description="回复完成后是否自动朗读（TTS）",
            requires_restart=False,
        ),
        SettingField(
            key="voice.tts_rate",
            type=int,
            default=0,
            label="朗读语速",
            description="朗读语速（-10 ~ 10）",
            minimum=-10,
            maximum=10,
            requires_restart=False,
        ),
        SettingField(
            key="voice.tts_volume",
            type=int,
            default=80,
            label="朗读音量",
            description="朗读音量（0 ~ 100）",
            minimum=0,
            maximum=100,
            requires_restart=False,
        ),
        SettingField(
            key="voice.tts_backend",
            type=str,
            default="system",
            label="朗读引擎",
            description="system=本机语音（离线）；model=自己的语音模型（OpenAI 兼容 /v1/audio/speech）",
            choices=("system", "model"),
            requires_restart=False,
        ),
        SettingField(
            key="voice.tts_api_base",
            type=str,
            default="http://127.0.0.1:8880/v1",
            label="语音服务地址",
            description="OpenAI 兼容接口根地址，含 /v1（Kokoro / GPT-SoVITS / CosyVoice 均可）",
            requires_restart=False,
        ),
        SettingField(
            key="voice.tts_api_key",
            type=str,
            default="",
            label="语音服务 API Key",
            description="服务端不校验就留空",
            requires_restart=False,
        ),
        SettingField(
            key="voice.tts_model",
            type=str,
            default="tts-1",
            label="语音模型",
            description="模型名（Kokoro：kokoro，OpenAI：tts-1，GPT-SoVITS：tts）",
            requires_restart=False,
        ),
        SettingField(
            key="voice.tts_local_server",
            type=str,
            default="",
            label="本地语音服务启动命令",
            description=(
                "可选。朗读时连不上语音服务，就用这条命令在后台无窗口拉起它"
                "（例：C:\\AI\\TTS\\environment\\Scripts\\python.exe "
                "C:\\AI\\TTS\\server.py --port 8890）"
            ),
            requires_restart=False,
        ),
        SettingField(
            key="voice.tts_voice",
            type=str,
            default="",
            label="朗读音色",
            description="音色名；本机引擎用系统音色，模型引擎填该模型的音色（如 af_bella / zf_xiaoxiao）",
            requires_restart=False,
        ),
        SettingField(
            key="voice.asr_language",
            type=str,
            default="auto",
            label="识别语言",
            description="语音识别语言（auto 跟随系统）",
            requires_restart=False,
        ),
        # ---- Provider ----
        SettingField(
            key="providers.default_provider_id",
            type=str,
            default="",
            label="默认 Provider",
            description="默认使用的 Provider 标识（空为自动选择）",
            requires_restart=False,
        ),
        # ---- 记忆 ----
        SettingField(
            key="memory.auto_extract",
            type=bool,
            default=True,
            label="自动提炼记忆",
            description="对话后自动提炼记忆",
            requires_restart=False,
        ),
        SettingField(
            key="memory.extract_limit",
            type=int,
            default=5,
            label="单次提炼条数",
            description="每次最多提炼几条",
            minimum=1,
            maximum=20,
            requires_restart=False,
        ),
        SettingField(
            key="memory.inject_max_items",
            type=int,
            default=8,
            label="单轮注入条数",
            description="每轮对话最多注入几条记忆",
            minimum=0,
            maximum=30,
            requires_restart=False,
        ),
        SettingField(
            key="memory.inject_budget_tokens",
            type=int,
            default=1200,
            label="记忆上下文预算",
            description="记忆占用的上下文预算（token）",
            minimum=200,
            maximum=8000,
            requires_restart=False,
        ),
        SettingField(
            key="memory.min_importance",
            type=float,
            default=0.3,
            label="记忆重要性阈值",
            description="低于该重要性的记忆不注入",
            minimum=0.0,
            maximum=1.0,
            requires_restart=False,
        ),
        # ---- 关系 ----
        SettingField(
            key="relationship.enabled",
            type=bool,
            default=True,
            label="启用关系演化",
            description="启用关系演化",
            requires_restart=False,
        ),
        SettingField(
            key="relationship.sensitivity",
            type=float,
            default=1.0,
            label="关系变化速度",
            description="关系变化速度倍率",
            minimum=0.1,
            maximum=5.0,
            requires_restart=False,
        ),
        # ---- 虚拟生活 ----
        SettingField(
            key="simulation.enabled",
            type=bool,
            default=True,
            label="虚拟时间推进",
            description="关闭软件后虚拟时间继续推进",
            requires_restart=False,
        ),
        SettingField(
            key="simulation.speed",
            type=float,
            default=1.0,
            label="虚拟时间流速",
            description="虚拟时间流速（1.0 = 与真实时间同速）",
            minimum=0.1,
            maximum=24.0,
            requires_restart=False,
        ),
        SettingField(
            key="journal.auto_generate",
            type=bool,
            default=True,
            label="自动生成日记",
            description="自动生成角色日记",
            requires_restart=False,
        ),
        # ---- 主动消息（本期只做配置，实现由后续版本负责）----
        SettingField(
            key="proactive.enabled",
            type=bool,
            default=False,
            label="启用主动消息",
            description="允许角色主动发起消息",
            requires_restart=False,
        ),
        SettingField(
            key="proactive.max_per_day",
            type=int,
            default=3,
            label="每日主动消息上限",
            description="每天最多主动发送几条消息",
            minimum=0,
            maximum=20,
            requires_restart=False,
        ),
        SettingField(
            key="proactive.quiet_hours",
            type=str,
            default="23:00-08:00",
            label="免打扰时段",
            description="免打扰时段，格式 HH:MM-HH:MM",
            pattern=QUIET_HOURS_PATTERN,
            requires_restart=False,
        ),
        SettingField(
            key="proactive.idle_minutes",
            type=int,
            default=45,
            label="多久没消息就主动开口",
            description="用户多久没有发消息后，角色主动发一条",
            minimum=5,
            maximum=1440,
            requires_restart=False,
        ),
        SettingField(
            key="proactive.followup_minutes",
            type=int,
            default=12,
            label="追问间隔",
            description="主动发过消息、用户没回时，隔多久再问一次",
            minimum=3,
            maximum=240,
            requires_restart=False,
        ),
        SettingField(
            key="proactive.max_nudges",
            type=int,
            default=2,
            label="单次追问次数",
            description="用户一直不回时，最多连续追问几条（0 = 只发不追问）",
            minimum=0,
            maximum=5,
            requires_restart=False,
        ),
        # ---- 对话 ----
        SettingField(
            key="chat.segment_reply",
            type=bool,
            default=True,
            label="分段回复（连发多条气泡）",
            description="长回复拆成多条短消息依次出现，更像真人在聊天",
            requires_restart=False,
        ),
        SettingField(
            key="chat.history_turns",
            type=int,
            default=12,
            label="上下文轮数",
            description="上下文保留最近几轮",
            minimum=0,
            maximum=50,
            requires_restart=False,
        ),
        # ---- 上下文压缩 ----
        SettingField(
            key="chat.context_compress",
            type=bool,
            default=True,
            label="自动压缩上下文",
            description="较早的对话整理成摘要，长聊不丢关键信息也不撑爆上下文",
            requires_restart=False,
        ),
        SettingField(
            key="chat.context_compact_chars",
            type=int,
            default=12000,
            label="压缩触发阈值（字符）",
            description="未压缩对话超过这个长度后，后台自动整理成摘要",
            minimum=3000,
            maximum=60000,
            requires_restart=False,
        ),
        SettingField(
            key="chat.context_keep_rounds",
            type=int,
            default=6,
            label="压缩后保留最近轮数",
            description="最近几轮保持原文，保证接话自然",
            minimum=2,
            maximum=20,
            requires_restart=False,
        ),
        SettingField(
            key="chat.context_summary_chars",
            type=int,
            default=1200,
            label="摘要长度上限（字符）",
            description="越长保留的细节越多，也越占上下文",
            minimum=400,
            maximum=4000,
            requires_restart=False,
        ),
        # ---- 网页映射（Web 聊天）----
        SettingField(
            key="web.enabled",
            type=bool,
            default=True,
            label="网页聊天",
            description="在本地端口上开一个网页，浏览器里也能和角色聊天",
            requires_restart=False,
        ),
        SettingField(
            key="web.port",
            type=int,
            default=8777,
            label="网页端口",
            description="网页聊天监听的端口（默认 8777）",
            minimum=1024,
            maximum=65535,
            requires_restart=False,
        ),
        SettingField(
            key="web.lan",
            type=bool,
            default=False,
            label="局域网访问",
            description="允许同一 WiFi 下的手机/平板打开网页（关闭时仅本机可访问）",
            requires_restart=False,
        ),
        SettingField(
            key="web.token",
            type=str,
            default="",
            label="访问口令",
            description="留空不需要口令；填写后打开网页要带这个口令",
            requires_restart=False,
        ),
    )
}

#: UI 设置页消费的 6 个键（V0.1 起保持不变，UI 与测试在依赖）
UI_CONSUMED_KEYS: tuple[str, ...] = (
    "ui.theme",
    "chat.temperature",
    "chat.max_tokens",
    "chat.streaming",
    "voice.enabled",
    "voice.auto_tts",
)

#: V0.2.1 新增：本地模型冷加载需要更长的首字节等待
V021_KEYS: tuple[str, ...] = (
    "chat.first_byte_timeout",
)

#: V0.2 新增的键（便于回归核对）
V02_KEYS: tuple[str, ...] = (
    "memory.auto_extract",
    "memory.extract_limit",
    "memory.inject_max_items",
    "memory.inject_budget_tokens",
    "memory.min_importance",
    "relationship.enabled",
    "relationship.sensitivity",
    "simulation.enabled",
    "simulation.speed",
    "journal.auto_generate",
    "proactive.enabled",
    "proactive.max_per_day",
    "proactive.quiet_hours",
    "proactive.idle_minutes",
    "proactive.followup_minutes",
    "proactive.max_nudges",
    "chat.segment_reply",
    "chat.history_turns",
)


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------
def _coerce_bool(value: Any) -> tuple[bool | None, str]:
    """把 0/1/"true"/"false"/"yes"/"no"/"on"/"off" 归一化为 bool。"""
    if isinstance(value, bool):
        return value, ""
    if isinstance(value, int) and value in (0, 1):
        return bool(value), ""
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in _TRUE_STRINGS:
            return True, ""
        if lowered in _FALSE_STRINGS:
            return False, ""
    return None, f"无法解释为布尔值（收到 {value!r}）"


def _coerce_number(value: Any, target: type) -> tuple[Any | None, str]:
    """把数值/数字字符串转换为 int 或 float。"""
    if isinstance(value, bool):
        return None, f"期望 {target.__name__}，实际为 bool"
    if isinstance(value, target):
        return value, ""
    if isinstance(value, (int, float)):
        if target is int:
            if float(value).is_integer():
                return int(value), ""
            return None, f"期望整数（收到 {value!r}）"
        return float(value), ""
    if isinstance(value, str):
        text = value.strip()
        try:
            parsed = int(text) if target is int else float(text)
        except ValueError:
            return None, f"无法解析为 {target.__name__}（收到 {value!r}）"
        return parsed, ""
    return None, f"期望 {target.__name__}，实际为 {type(value).__name__}"


def validate(key: str, value: Any) -> ValidationResult:
    """校验 ``key=value``，永不抛异常——不适配的值回退为默认值。

    返回的 ``ValidationResult.value`` 即为"应当写入的值"，
    ``reason`` 为面向用户的修正提示（无修正时为空串）。
    """
    meta = SCHEMA.get(key)
    if meta is None:
        # 未知键：允许写入（老版本兼容），由调用方打 WARNING
        return ValidationResult(ok=True, value=value, key=key, unknown=True)

    if value is None:
        # set(key, None) 语义：恢复默认
        return ValidationResult(ok=True, value=None, key=key)

    expected = meta.type if isinstance(meta.type, tuple) else (meta.type,)
    reason = ""

    # ---- bool ----
    if bool in expected:
        coerced, why = _coerce_bool(value)
        if coerced is None:
            return ValidationResult(
                ok=True, value=meta.default, reason=f"{why}，已回退默认值",
                key=key, coerced=True,
            )
        changed = coerced is not value and not (
            isinstance(value, bool) and coerced == value
        )
        return ValidationResult(
            ok=True, value=coerced,
            reason="已规范化为布尔值" if changed else "",
            key=key, coerced=changed,
        )

    # ---- 数值 ----
    if int in expected or float in expected:
        target = int if int in expected else float
        number, why = _coerce_number(value, target)
        if number is None:
            return ValidationResult(
                ok=True, value=meta.default, reason=f"{why}，已回退默认值",
                key=key, coerced=True,
            )
        final = number
        if meta.minimum is not None and final < meta.minimum:
            final = meta.minimum
            reason = f"低于最小值 {meta.minimum}，已钳制为 {final}"
        elif meta.maximum is not None and final > meta.maximum:
            final = meta.maximum
            reason = f"超过最大值 {meta.maximum}，已钳制为 {final}"
        return ValidationResult(
            ok=True, value=final, reason=reason, key=key, coerced=bool(reason),
        )

    # ---- 字符串 ----
    if str in expected:
        if not isinstance(value, str):
            return ValidationResult(
                ok=True, value=meta.default,
                reason=f"期望字符串，实际为 {type(value).__name__}，已回退默认值",
                key=key, coerced=True,
            )
        if meta.pattern and not re.match(meta.pattern, value):
            return ValidationResult(
                ok=True, value=meta.default,
                reason=f"格式非法（应为 {meta.pattern}），已回退默认值",
                key=key, coerced=True,
            )
        if meta.choices is not None and value not in meta.choices:
            return ValidationResult(
                ok=True, value=meta.default,
                reason=f"取值必须是 {meta.choices} 之一，已回退默认值",
                key=key, coerced=True,
            )
        return ValidationResult(ok=True, value=value, key=key)

    # ---- 其他类型 ----
    if not isinstance(value, expected):
        return ValidationResult(
            ok=True, value=meta.default,
            reason=f"期望类型 {expected}，已回退默认值",
            key=key, coerced=True,
        )
    return ValidationResult(ok=True, value=value, key=key)


def all_defaults() -> dict[str, Any]:
    """全部键的默认值表。"""
    return {key: f.default for key, f in SCHEMA.items()}


def fields_for(prefix: str) -> Iterable[SettingField]:
    """按命名空间前缀（如 ``chat.``）筛选字段。"""
    for key, f in SCHEMA.items():
        if key.startswith(prefix):
            yield f


def describe() -> list[dict[str, Any]]:
    """导出为可序列化的描述表（供文档与 UI 使用）。"""
    return [
        {
            "key": f.key,
            "type": f.type.__name__ if isinstance(f.type, type) else str(f.type),
            "default": f.default,
            "label": f.label or f.key,
            "description": f.description,
            "choices": list(f.choices) if f.choices else None,
            "choice_labels": dict(f.choice_labels) if f.choice_labels else None,
            "minimum": f.minimum,
            "maximum": f.maximum,
            "pattern": f.pattern,
            "requires_restart": f.requires_restart,
        }
        for f in SCHEMA.values()
    ]
