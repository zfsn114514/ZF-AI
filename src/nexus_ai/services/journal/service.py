"""JournalService：角色日记（角色第一人称视角）。

要点
----
* **同一天追加到同一条 entry**，不是每天新建；
* 内容是**角色视角的第一人称**，不是对话记录的复制；
* 没有配置模型时用**模板拼接**生成正文，**绝不返回空**；
* 超过 2000 字时保留最近内容并加「……」前缀；
* 只写角色能看到的事：只使用「用户对角色说的话」与「角色自己的回复」。
"""
from __future__ import annotations

import logging
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .models import MOOD_CALM, JournalEntry
from .repository import (
    InMemoryJournalRepository,
    JournalRepository,
    new_entry_id,
)
from .sentiment import estimate_sentiment, mood_from_sentiment

_logger = logging.getLogger(__name__)

__all__ = ["JournalService", "create_journal_service", "MAX_CONTENT_CHARS"]

#: 单条日记的最大字数（超出保留最近内容并加「……」前缀）
MAX_CONTENT_CHARS = 2000

#: 模板里对用户的称呼（可在构造时覆盖）
DEFAULT_USER_PRONOUN = "他"

#: 心情对应的收尾短句
_MOOD_TAIL = {
    "愉快": "今天的心情不错。",
    "低落": "今天有点提不起劲。",
    "平静": "一切如常。",
}

_PUNCT_RE = re.compile(r"[。！？!?，,、；;：:\s]+")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _date_of(virtual_now: str) -> str:
    """从虚拟时间字符串取日期部分（``YYYY-MM-DD``）。"""
    text = (virtual_now or "").strip()
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return text[:10]
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _condense(text: str, limit: int) -> str:
    """压缩一句话：去首尾标点与空白，截断到 limit 字。"""
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^[「『\"'“”\s]+", "", cleaned)
    cleaned = re.sub(r"[」』\"'“”\s]+$", "", cleaned)
    cleaned = cleaned.rstrip("。！？!?，,、；;：:")
    if len(cleaned) > limit:
        cleaned = cleaned[:limit].rstrip("。！？!?，,、；;：:")
    return cleaned


def _keyword(text: str, limit: int = 12) -> str:
    """抽取一个短关键词（取最长的无标点片段）。"""
    segments = [seg for seg in _PUNCT_RE.split(text or "") if seg.strip()]
    if not segments:
        return ""
    best = max(segments, key=len)
    return best[:limit]


def _clean_essay(text: str) -> str:
    """去掉模型偶尔加上的「日记：」、代码块和多余空行。"""
    value = (text or "").strip()
    value = re.sub(r"^```[a-zA-Z]*\s*", "", value)
    value = re.sub(r"\s*```$", "", value).strip()
    value = re.sub(r"^(今天的)?日记[：:]\s*", "", value)
    value = re.sub(r"\n{3,}", "\n\n", value).strip()
    return value


def _looks_like_flat_log(text: str) -> bool:
    """检测「今天他问我…我说…一切如常」式流水账，命中则先做去重改写。"""
    if len(text) < 80:
        return True
    return text.count("今天他问我") > 1 or text.count("一切如常") > 1


def _distill_flat_log(text: str) -> str:
    """把旧流水账去掉重复句式，只保留「发生过什么」的事实。"""
    value = (text or "").strip()
    value = value.replace("今天他问我", "他提到：")
    value = value.replace("我说", "我回应：")
    value = value.replace("一切如常。", "")
    value = re.sub(r"\n{2,}", "\n", value)
    return value.strip()


class JournalService:
    """角色日记服务。

    :param repository: 日记仓库（默认内存实现）。
    :param narrator: 可选的叙述者 ``(character_id, user_text, assistant_text,
        mood, virtual_now) -> str``。配置模型时可由 LLM 生成更自然的日记；
        缺省时使用内置模板（**永不返回空**）。
    :param sentiment_service: 可选的关系服务，用于 ``estimate_sentiment``；
        缺省时使用本地启发式。
    :param user_pronoun: 日记中对用户的称呼，默认「他」。
    """

    def __init__(
        self,
        repository: JournalRepository | None = None,
        *,
        narrator: Callable[[str, str, str, str, str], str] | None = None,
        essay_narrator: Callable[[str, str, str, str, str, str], str] | None = None,
        sentiment_service: Any = None,
        user_pronoun: str = DEFAULT_USER_PRONOUN,
    ) -> None:
        self._repo: JournalRepository = repository or InMemoryJournalRepository()
        self._narrator = narrator
        self._essay_narrator = essay_narrator
        self._sentiment_service = sentiment_service
        self._pronoun = user_pronoun or DEFAULT_USER_PRONOUN
        self._write_lock = threading.Lock()

    def attach_essay_narrator(
        self, narrator: Callable[[str, str, str, str, str, str], str] | None
    ) -> None:
        """接入「整篇日记」叙述器；配置后当天日记会被重写成一篇小作文。"""
        self._essay_narrator = narrator

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def list_entries(self, character_id: str, limit: int = 30) -> list[JournalEntry]:
        """列出该角色的日记（按日期倒序）。"""
        return self._repo.list_entries(character_id, limit)

    def get_or_create_today(
        self, character_id: str, virtual_now: str
    ) -> JournalEntry:
        """取当天日记；不存在则创建一条空的。"""
        date = _date_of(virtual_now)
        existing = self._repo.get_by_date(character_id, date)
        if existing is not None and existing.source != "manual":
            return existing
        entry = JournalEntry(
            id=new_entry_id(),
            character_id=character_id,
            entry_date=date,
            content="",
            mood=MOOD_CALM,
            created_at=_now_iso(),
            updated_at=_now_iso(),
        )
        return self._repo.save(entry)

    # ------------------------------------------------------------------
    # 写入
    # ------------------------------------------------------------------
    def append_turn(
        self,
        character_id: str,
        user_text: str,
        assistant_text: str,
        virtual_now: str,
    ) -> JournalEntry:
        """把一轮对话并入当天日记（同一天多次调用是**追加**）。

        接入 ``essay_narrator`` 时不再逐段拼接，而是把「今天已写的日记 +
        本段新对话」重写成一篇完整的小作文，整条 entry 覆盖更新。
        """
        with self._write_lock:
            entry = self.get_or_create_today(character_id, virtual_now)

            sentiment = self._estimate_sentiment(user_text)
            mood = mood_from_sentiment(sentiment)

            essay = self._compose_essay(
                character_id,
                entry.content.strip(),
                user_text,
                assistant_text,
                mood,
                virtual_now,
            )
            if essay:
                combined = essay
            else:
                paragraph = self._compose_paragraph(
                    character_id, user_text, assistant_text, mood, virtual_now
                )
                if not paragraph:
                    paragraph = _MOOD_TAIL.get(mood, _MOOD_TAIL[MOOD_CALM])

                content = entry.content.strip()
                combined = f"{content}\n{paragraph}" if content else paragraph

            if len(combined) > MAX_CONTENT_CHARS:
                # 保留最近内容，前缀「……」
                combined = "……" + combined[-MAX_CONTENT_CHARS:]

            entry.content = combined
            entry.mood = mood
            entry.updated_at = _now_iso()
            return self._repo.save(entry)

    def add_manual(self, character_id: str, content: str) -> JournalEntry:
        """手动补写一条日记（不与当天对话日记合并）。"""
        text = (content or "").strip()
        entry = JournalEntry(
            id=new_entry_id(),
            character_id=character_id,
            entry_date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            content=text,
            mood=MOOD_CALM,
            created_at=_now_iso(),
            updated_at=_now_iso(),
            source="manual",
        )
        return self._repo.save(entry)

    def delete_entry(self, entry_id: str) -> None:
        """删除一条日记。"""
        self._repo.delete(entry_id)

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _estimate_sentiment(self, user_text: str) -> float:
        service = self._sentiment_service
        if service is not None:
            estimator = getattr(service, "estimate_sentiment", None)
            if callable(estimator):
                try:
                    return float(estimator(user_text))
                except Exception as exc:  # noqa: BLE001 - 降级
                    _logger.debug("关系服务情感估计失败，改用本地启发式：%s", exc)
        return estimate_sentiment(user_text)

    def _compose_essay(
        self,
        character_id: str,
        existing: str,
        user_text: str,
        assistant_text: str,
        mood: str,
        virtual_now: str,
    ) -> str:
        """用模型把当天日记重写成一篇小作文；失败或不像文章时返回空串。"""
        if self._essay_narrator is None:
            return ""
        # 旧内容如果是「今天他问我…一切如常」的流水账，先去掉重复句式，
        # 只把事实交给模型，避免它把「问了几次」当成新剧情。
        base = _distill_flat_log(existing) if _looks_like_flat_log(existing) else existing
        try:
            essay = self._essay_narrator(
                character_id, base, user_text, assistant_text, mood, virtual_now
            )
        except Exception as exc:  # noqa: BLE001 - 降级到逐段模板
            _logger.warning("日记小作文生成失败，改用模板：%s", exc)
            return ""
        if not isinstance(essay, str):
            return ""
        text = _clean_essay(essay)
        if _looks_like_flat_log(text):
            _logger.info("日记小作文仍像流水账，保留模板追加（角色 %s）", character_id)
            return ""
        return text

    def _compose_paragraph(
        self,
        character_id: str,
        user_text: str,
        assistant_text: str,
        mood: str,
        virtual_now: str,
    ) -> str:
        """生成一段第一人称日记正文。"""
        # 有模型时可用 LLM 润色；失败或未配置时走模板（不返回空）
        if self._narrator is not None:
            try:
                narrated = self._narrator(
                    character_id, user_text, assistant_text, mood, virtual_now
                )
                if isinstance(narrated, str) and narrated.strip():
                    return narrated.strip()
            except Exception as exc:  # noqa: BLE001 - 降级到模板
                _logger.warning("日记叙述生成失败，改用模板：%s", exc)

        pronoun = self._pronoun
        ask = _condense(user_text, 30)
        reply = _condense(assistant_text, 40)

        parts: list[str] = []
        if ask:
            parts.append(f"今天{pronoun}问我{ask}。")
        elif reply:
            parts.append(f"今天{pronoun}来找我了。")
        if reply:
            parts.append(f"我说{reply}。")
        if not parts:
            keyword = _keyword(user_text) or _keyword(assistant_text)
            if keyword:
                parts.append(f"今天{pronoun}提到了{keyword}。")
            else:
                parts.append("今天没什么特别的事。")
        parts.append(_MOOD_TAIL.get(mood, _MOOD_TAIL[MOOD_CALM]))
        return "".join(parts)


# ---------------------------------------------------------------------------
# 工厂
# ---------------------------------------------------------------------------
def default_data_dir() -> Path:
    """默认数据目录：``%APPDATA%/NexusAI``（Windows）或 ``~/.nexus_ai``。"""
    env = os.environ.get("NEXUS_AI_DATA_DIR")
    if env:
        return Path(env)
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home())
        return Path(base) / "NexusAI"
    return Path.home() / ".nexus_ai"


def create_journal_service(
    repository: JournalRepository | None = None,
    *,
    narrator: Callable[[str, str, str, str, str], str] | None = None,
    essay_narrator: Callable[[str, str, str, str, str, str], str] | None = None,
    sentiment_service: Any = None,
    data_dir: str | Path | None = None,
) -> JournalService:
    """创建日记服务。

    未注入仓库时使用 JSON 文件后端（跨重启保留日记），
    Agent 02 的 ``journals`` 表就绪后由调用方注入 SQLite 实现即可。
    """
    if repository is None:
        from .repository import JsonFileJournalRepository

        directory = Path(data_dir) if data_dir else default_data_dir()
        repository = JsonFileJournalRepository(directory / "journals.json")
    return JournalService(
        repository,
        narrator=narrator,
        essay_narrator=essay_narrator,
        sentiment_service=sentiment_service,
    )
