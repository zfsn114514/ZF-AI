"""群聊编排：多个 AI 角色 + 用户在同一条消息流里聊天。

设计要点
--------
* **谁说话由「场记」判定**，不是固定轮询：每轮先让模型看一遍群聊记录，
  按各成员的设定判断「谁会想开口」，可以只回一个人，也可以没人接话。
* **AI 之间也会接话**：一个成员说完后，再问一次「还有谁想接着说」，
  有人接就继续，没人接就自然停下（有上限，避免自嗨刷屏）。
* **每个成员用自己的模型与人格**：通过 ``ChatService.stream_completion``
  复用角色专属 Provider、记忆与关系上下文。
* 群与消息落在 ``chat_groups`` / ``chat_group_messages``（与单角色对话同库），
  不污染角色的一对一历史。
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from typing import Any, Callable

from nexus_ai.core.models import Character

from .repository import resolve_repository

logger = logging.getLogger(__name__)

__all__ = ["GroupChatService"]

#: 一个用户消息最多触发多少条 AI 发言（含 AI 之间互聊）
DEFAULT_MAX_TURNS = 4
#: 群成员上下限
MIN_MEMBERS = 2
MAX_MEMBERS = 8
#: 发给模型的历史消息条数上限（群聊比单聊更容易变长）
_HISTORY_LIMIT = 30
#: 相邻两位成员发言之间的停顿（秒），让界面看起来像真人在打字
_SPEAK_GAP = 0.35

_DIRECTOR_MAX_TOKENS = 200


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _hhmm() -> str:
    return time.strftime("%H:%M")


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def _short(text: str, limit: int = 60) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class GroupChatService:
    """群聊的增删改查 + 一轮多人对话编排。"""

    def __init__(
        self,
        *,
        chat: Any,
        characters: Any,
        settings: Any = None,
        repository: Any = None,
    ) -> None:
        self._chat = chat
        self._characters = characters
        self._settings = settings
        self._repository = repository
        self._lock = threading.RLock()
        #: 正在进行的群聊回合：group_id → (generation_id, cancel_event)
        self._active: dict[str, tuple[str, threading.Event]] = {}

    # ------------------------------------------------------------------
    # 基础设施
    # ------------------------------------------------------------------
    @property
    def repository(self) -> Any:
        if self._repository is None:
            raw = getattr(self._chat, "group_repository", None)
            if raw is None:
                # 装配层没注入仓储时不能让群聊静默丢失：明确告警再退回内存
                logger.warning("群聊仓储未注入，本次运行使用内存实现（重启后群聊会丢失）")
            self._repository = resolve_repository(raw)
        return self._repository

    def _characters_by_id(self) -> dict[str, Character]:
        try:
            items = list(self._characters.list_characters())
        except Exception:  # noqa: BLE001 - 角色服务不可用时群聊直接报空
            items = []
        return {str(getattr(c, "id", "")): c for c in items}

    def _settings_int(self, key: str, default: int) -> int:
        if self._settings is None:
            return default
        try:
            return int(self._settings.get(key, default))
        except Exception:  # noqa: BLE001
            return default

    # ------------------------------------------------------------------
    # 群档案
    # ------------------------------------------------------------------
    @staticmethod
    def message_payload(message: dict) -> dict[str, Any]:
        """群消息的统一出口（接口与 SSE 共用，字段与前端渲染对齐）。"""
        metadata = message.get("metadata") if isinstance(message.get("metadata"), dict) else {}
        return {
            "id": str(message.get("id", "")),
            "role": str(message.get("role", "assistant")),
            "speaker_id": str(message.get("speaker_id", "")),
            "speaker_name": str(message.get("speaker_name", "")),
            "content": str(message.get("content", "")),
            "timestamp": str(metadata.get("display_ts", "")),
            "thinking": str(metadata.get("thinking", "")),
            "created_at": str(message.get("created_at", "")),
        }

    def _member_payload(self, character: Any) -> dict[str, Any]:
        return {
            "id": str(getattr(character, "id", "")),
            "name": str(getattr(character, "name", "")) or "未命名角色",
            "persona": str(getattr(character, "persona", "") or ""),
            "avatar_color": str(getattr(character, "avatar_color", "") or ""),
        }

    def _decorate(self, group: dict, characters: dict[str, Character]) -> dict[str, Any]:
        members = [
            self._member_payload(characters[cid])
            for cid in group.get("member_ids", [])
            if cid in characters
        ]
        last = None
        try:
            last = self.repository.last_message(group["id"])
        except Exception:  # noqa: BLE001
            last = None
        return {
            "id": group["id"],
            "name": group["name"],
            "avatar_color": group.get("avatar_color", ""),
            "member_ids": list(group.get("member_ids", [])),
            "members": members,
            "created_at": group.get("created_at", ""),
            "updated_at": group.get("updated_at", ""),
            "last_message": (
                {
                    "content": _short(last.get("content", ""), 48),
                    "speaker_name": str(last.get("speaker_name", "")),
                    "role": str(last.get("role", "")),
                    "created_at": str(last.get("created_at", "")),
                }
                if last
                else None
            ),
        }

    def list_groups(self) -> list[dict[str, Any]]:
        characters = self._characters_by_id()
        groups = [g for g in self.repository.list_groups() if g.get("member_ids")]
        return [self._decorate(g, characters) for g in groups]

    def get_group(self, group_id: str) -> dict[str, Any] | None:
        group = self.repository.get_group(group_id)
        if group is None:
            return None
        return self._decorate(group, self._characters_by_id())

    def _clean_members(self, member_ids: Any) -> list[str]:
        characters = self._characters_by_id()
        cleaned: list[str] = []
        for raw in member_ids or []:
            cid = str(raw or "")
            if cid and cid in characters and cid not in cleaned:
                cleaned.append(cid)
        return cleaned

    def create_group(self, name: str, member_ids: Any) -> dict[str, Any]:
        members = self._clean_members(member_ids)
        if len(members) < MIN_MEMBERS:
            raise ValueError("群聊至少需要两位 AI 成员")
        if len(members) > MAX_MEMBERS:
            raise ValueError(f"群成员最多 {MAX_MEMBERS} 位")
        group = self.repository.save_group(
            {
                "name": (str(name or "").strip() or "新的群聊")[:40],
                "member_ids": members,
                "updated_at": _now_iso(),
            }
        )
        return self._decorate(group, self._characters_by_id())

    def update_group(
        self,
        group_id: str,
        *,
        name: str | None = None,
        member_ids: Any = None,
    ) -> dict[str, Any]:
        group = self.repository.get_group(group_id)
        if group is None:
            raise ValueError("群聊不存在")
        if member_ids is not None:
            cleaned = self._clean_members(member_ids)
            if len(cleaned) < MIN_MEMBERS:
                raise ValueError("群聊至少需要两位 AI 成员")
            if len(cleaned) > MAX_MEMBERS:
                raise ValueError(f"群成员最多 {MAX_MEMBERS} 位")
            group["member_ids"] = cleaned
        if name is not None:
            group["name"] = (str(name).strip() or group.get("name") or "群聊")[:40]
        group["updated_at"] = _now_iso()
        saved = self.repository.save_group(group)
        return self._decorate(saved, self._characters_by_id())

    def delete_group(self, group_id: str) -> None:
        self.cancel(group_id)
        self.repository.delete_group(group_id)

    def history(self, group_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
        if self.repository.get_group(group_id) is None:
            raise ValueError("群聊不存在")
        return self.repository.list_messages(group_id, limit=limit)

    # ------------------------------------------------------------------
    # 取消
    # ------------------------------------------------------------------
    def cancel(self, group_id: str) -> bool:
        with self._lock:
            active = self._active.get(group_id)
        if active is None:
            return False
        active[1].set()
        return True

    # ------------------------------------------------------------------
    # 一轮对话
    # ------------------------------------------------------------------
    def start_turn(
        self,
        group_id: str,
        text: str,
        emit: Callable[[str, dict[str, Any]], None],
    ) -> str:
        """启动一轮群聊（后台线程），立即返回 generation_id。

        ``emit(event, payload)`` 会被多个线程安全地串行调用：
        ``user_message`` / ``speaker_start`` / ``chunk`` / ``message`` /
        ``turn_end`` / ``idle`` / ``done`` / ``error``。
        """
        group = self.repository.get_group(group_id)
        if group is None:
            raise ValueError("群聊不存在")
        members = self._clean_members(group.get("member_ids"))
        if len(members) < MIN_MEMBERS:
            raise ValueError("群聊成员不足两位，请先补充成员")

        generation_id = _new_id()
        cancel_event = threading.Event()
        with self._lock:
            previous = self._active.get(group_id)
            if previous is not None:
                previous[1].set()
            self._active[group_id] = (generation_id, cancel_event)

        thread = threading.Thread(
            target=self._run_turn,
            args=(generation_id, group, members, text, emit, cancel_event),
            daemon=True,
            name=f"group-gen-{generation_id}",
        )
        thread.start()
        return generation_id

    # -- 回合主体 -------------------------------------------------------
    def _run_turn(
        self,
        generation_id: str,
        group: dict,
        member_ids: list[str],
        text: str,
        emit: Callable[[str, dict[str, Any]], None],
        cancel: threading.Event,
    ) -> None:
        group_id = group["id"]
        created: list[dict] = []

        def send(event: str, payload: dict) -> None:
            try:
                emit(event, payload)
            except Exception:  # noqa: BLE001 - 前端断开不影响落库
                logger.debug("群聊事件投递失败（%s）", event, exc_info=True)

        try:
            characters = self._characters_by_id()
            roster = [characters[cid] for cid in member_ids if cid in characters]
            if len(roster) < MIN_MEMBERS:
                raise RuntimeError("群成员角色已不存在，请重新编辑群聊")

            user_message = self.repository.append_message(
                group_id,
                {
                    "role": "user",
                    "content": str(text or "").strip(),
                    "created_at": _now_iso(),
                    "metadata": {"display_ts": _hhmm()},
                },
            )
            self.repository.touch_group(group_id)
            send("user_message", {"message": user_message})

            history = self.repository.list_messages(group_id, limit=_HISTORY_LIMIT)
            max_turns = max(1, min(8, self._settings_int("group.max_turns", DEFAULT_MAX_TURNS)))

            spoken: list[str] = []
            plan = self._plan_speakers(
                group, roster, history, phase="react", user_text=str(text or ""), cancel=cancel
            )
            for speaker in plan[:2]:
                if cancel.is_set() or len(spoken) >= max_turns:
                    break
                if self._speak(group, speaker, roster, history, send, cancel):
                    spoken.append(speaker.id)
                    history = self.repository.list_messages(group_id, limit=_HISTORY_LIMIT)

            # AI 之间接话：谁被点到名谁先接，没人被点名再交给场记判断
            while spoken and len(spoken) < max_turns and not cancel.is_set():
                last = history[-1] if history else None
                speaker = None
                if last and str(last.get("role")) == "assistant":
                    speaker = self._addressed(
                        str(last.get("content") or ""),
                        roster,
                        exclude_id=str(last.get("speaker_id") or ""),
                    )
                if speaker is None:
                    picked = self._plan_speakers(
                        group,
                        roster,
                        history,
                        phase="continue",
                        last_speaker=spoken[-1],
                        cancel=cancel,
                    )
                    speaker = picked[0] if picked else None
                if speaker is None or speaker.id == spoken[-1]:
                    break
                if not self._speak(group, speaker, roster, history, send, cancel):
                    break
                spoken.append(speaker.id)
                history = self.repository.list_messages(group_id, limit=_HISTORY_LIMIT)

            if not spoken:
                send("idle", {"reason": "没人想接话"})
            send("done", {"spoken": spoken, "messages": history[-6:]})
        except Exception as exc:  # noqa: BLE001 - 群聊失败必须回给界面
            logger.warning("群聊回合失败（%s）：%s", group_id, exc, exc_info=True)
            send("error", {"error": f"群聊生成失败：{exc}"})
        finally:
            with self._lock:
                active = self._active.get(group_id)
                if active is not None and active[0] == generation_id:
                    self._active.pop(group_id, None)

    # -- 场记：谁想说话 -------------------------------------------------
    def _plan_speakers(
        self,
        group: dict,
        roster: list[Character],
        history: list[dict],
        *,
        phase: str,
        user_text: str = "",
        last_speaker: str = "",
        cancel: threading.Event,
    ) -> list[Character]:
        if phase == "react":
            forced = self._mentioned(user_text, roster)
            if forced:
                return forced
        if cancel.is_set():
            return []

        director = roster[0]
        prompt = self._director_prompt(
            group,
            roster,
            history,
            phase=phase,
            user_text=user_text,
            last_speaker=last_speaker,
        )
        raw = ""
        try:
            raw = self._chat.stream_completion(
                director.id,
                [
                    {
                        "role": "system",
                        "content": (
                            f"你是群聊「{group.get('name') or '群聊'}」的场记，"
                            "只判断谁想发言，不替任何人说话。"
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
                cancel_check=cancel,
                max_tokens=_DIRECTOR_MAX_TOKENS,
                temperature=0.4,
            )
        except Exception as exc:  # noqa: BLE001 - 场记失败就按规则兜底
            logger.info("群聊场记判定失败（%s），改用兜底规则：%s", group.get("id"), exc)
            raw = ""

        names = self._parse_names(raw, roster)
        if not names and not raw.strip() and phase == "react":
            # 场记完全没吭声（模型不可用等）：兜底让一位最久没说话的人应一声，
            # 避免"用户发了消息、群里毫无反应"的假死感。
            names = [self._rotation_pick(roster, history)]
        if phase == "continue":
            names = [n for n in names if n.name != last_speaker][:1]
            return names
        # 回应阶段最多两位：第二位生成时已经能看到第一位的发言（历史会刷新），
        # 所以不是"抢答"，而是"接话"；剩下的人交给后续的接话判定。
        return names[:2]

    @staticmethod
    def _mentioned(text: str, roster: list[Character]) -> list[Character]:
        """用户在消息里叫到谁（``@名字`` 或直接称呼），就让谁先开口。"""
        if not text:
            return []
        found: list[tuple[int, Character]] = []
        for member in roster:
            name = member.name.strip()
            if not name:
                continue
            pos = text.find(name)
            if pos >= 0:
                found.append((pos, member))
        found.sort(key=lambda item: item[0])
        return [member for _, member in found][:2]

    @staticmethod
    def _addressed(text: str, roster: list[Character], *, exclude_id: str) -> Character | None:
        """发言里点到谁，就让谁接——"@名字" 与直接称呼都算。"""
        best: Character | None = None
        best_pos = len(text) + 1
        for member in roster:
            if member.id == exclude_id:
                continue
            name = member.name.strip()
            if not name:
                continue
            pos = text.find(name)
            if 0 <= pos < best_pos:
                best, best_pos = member, pos
        return best

    @staticmethod
    def _rotation_pick(roster: list[Character], history: list[dict]) -> Character:
        spoken = [
            str(m.get("speaker_name", "")) for m in history if m.get("role") == "assistant"
        ]
        for member in roster:
            if member.name not in spoken[-len(roster) :]:
                return member
        return roster[0]

    @staticmethod
    def _parse_names(raw: str, roster: list[Character]) -> list[Character]:
        text = (raw or "").strip()
        if not text:
            return []
        data: Any = None
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            try:
                data = json.loads(text[start : end + 1])
            except (ValueError, TypeError):
                data = None
        candidates: list[str] = []
        if isinstance(data, dict):
            for key in ("speakers", "speak", "reply", "names"):
                value = data.get(key)
                if isinstance(value, list):
                    candidates = [str(item) for item in value]
                    break
                if isinstance(value, str) and value.strip():
                    candidates = [value]
                    break
            if not candidates:
                return []  # 明确的空数组 = 没人想说话
        if not candidates:
            # 没给出 JSON：按名字出现顺序兜底提取
            found: list[tuple[int, Character]] = []
            for member in roster:
                index = text.find(member.name)
                if index >= 0:
                    found.append((index, member))
            return [member for _, member in sorted(found, key=lambda item: item[0])]
        picked: list[Character] = []
        for item in candidates:
            item = item.strip().lstrip("@").strip()
            if not item:
                continue
            for member in roster:
                if member.name == item and member not in picked:
                    picked.append(member)
                    break
            else:
                for member in roster:
                    if item and (item in member.name or member.name in item) and member not in picked:
                        picked.append(member)
                        break
        return picked

    def _director_prompt(
        self,
        group: dict,
        roster: list[Character],
        history: list[dict],
        *,
        phase: str,
        user_text: str = "",
        last_speaker: str = "",
    ) -> str:
        cast = "\n".join(
            f"- {member.name}：{_short(getattr(member, 'persona', '') or '没有额外设定', 90)}"
            for member in roster
        )
        lines = []
        for message in history[-16:]:
            if message.get("role") == "user":
                label = "用户"
            else:
                label = str(message.get("speaker_name") or "某位成员")
            lines.append(f"{label}：{_short(message.get('content', ''), 160)}")
        transcript = "\n".join(lines) or "（群里还没有消息）"

        if phase == "react":
            task = f"用户刚在群里说：{_short(user_text, 200)}\n\n现在判断：谁会想回应这句话？"
            rules = (
                "1. 不是每个人都必须回；只选真正会接话的人，最多 2 位；\n"
                "2. 被 @ 点名的人必须第一个回；\n"
                "3. 结合每个人的性格判断：爱凑热闹的会更积极，冷淡的会沉默；\n"
                "4. 如果这句话谁都不想接，就返回空数组。"
            )
        else:
            task = f"刚才「{last_speaker}」说了最后一句。现在判断：还有谁想接着说？"
            rules = (
                "1. 只有真的被触动、想反驳、想接梗或想补充的人才说话，最多 1 位；\n"
                "2. 不要选刚才说话的人；\n"
                "3. 如果话题已经聊完了，就返回空数组——不要为了热闹硬接。"
            )
        return (
            f"群成员：\n{cast}\n\n"
            f"最近的群聊记录：\n{transcript}\n\n"
            f"{task}\n\n规则：\n{rules}\n\n"
            '只输出 JSON，格式：{"speakers":["名字"],"reason":"一句话理由"}，'
            "不要输出 JSON 之外的任何内容。"
        )

    # -- 让某位成员说话 -------------------------------------------------
    def _speak(
        self,
        group: dict,
        speaker: Character,
        roster: list[Character],
        history: list[dict],
        send: Callable[[str, dict], None],
        cancel: threading.Event,
    ) -> bool:
        """生成一条成员发言；返回是否真的说出口（空回复视为没说）。"""
        if cancel.is_set():
            return False
        placeholder = {
            "id": _new_id(),
            "group_id": group["id"],
            "role": "assistant",
            "speaker_id": speaker.id,
            "speaker_name": speaker.name,
            "content": "",
            "created_at": _now_iso(),
            "metadata": {"display_ts": _hhmm(), "streaming": True},
        }
        send("speaker_start", {"message": placeholder})

        messages = self._speaker_messages(group, speaker, roster, history)
        chunks: list[str] = []
        thinking: list[str] = []

        def on_chunk(delta: str) -> None:
            chunks.append(delta)
            send(
                "chunk",
                {
                    "message_id": placeholder["id"],
                    "speaker_id": speaker.id,
                    "speaker_name": speaker.name,
                    "text": delta,
                },
            )

        def on_thinking(delta: str) -> None:
            thinking.append(delta)

        try:
            self._chat.stream_completion(
                speaker.id,
                messages,
                on_chunk=on_chunk,
                on_thinking=on_thinking,
                cancel_check=cancel,
            )
        except Exception as exc:  # noqa: BLE001 - 单个人失败不拖垮整轮
            known_cancel = type(exc).__name__ == "StreamCancelled"
            if not known_cancel:
                logger.info("群聊成员 %s 生成失败：%s", speaker.name, exc)
                send(
                    "turn_error",
                    {
                        "speaker_id": speaker.id,
                        "speaker_name": speaker.name,
                        "message_id": placeholder["id"],
                        "error": f"{speaker.name} 这次没能说话：{exc}",
                    },
                )
            send("turn_end", {"speaker_id": speaker.id, "message_id": placeholder["id"], "skipped": True})
            return False

        content = "".join(chunks).strip()
        if cancel.is_set():
            send("turn_end", {"speaker_id": speaker.id, "message_id": placeholder["id"], "skipped": True})
            return False
        if not content or content.strip("… .。") == "":
            # 模型选择不说话（「……」）：不落库，也不显示空气泡
            send("turn_end", {"speaker_id": speaker.id, "message_id": placeholder["id"], "skipped": True})
            return False

        stored = self.repository.append_message(
            group["id"],
            {
                "id": placeholder["id"],
                "role": "assistant",
                "speaker_id": speaker.id,
                "speaker_name": speaker.name,
                "content": content,
                "created_at": _now_iso(),
                "metadata": {
                    "display_ts": _hhmm(),
                    "thinking": "".join(thinking).strip(),
                },
            },
        )
        self.repository.touch_group(group["id"])
        send("message", {"message": stored})
        send("turn_end", {"speaker_id": speaker.id, "message_id": stored["id"]})
        time.sleep(_SPEAK_GAP)
        return True

    def _speaker_messages(
        self,
        group: dict,
        speaker: Character,
        roster: list[Character],
        history: list[dict],
    ) -> list[dict]:
        names = "、".join(member.name for member in roster)
        rules = (
            f"【群聊场景】你现在在群聊「{group.get('name') or '群聊'}」里，"
            f"群成员有：{names}，用户也在群里。\n"
            "这是多人聊天，你只能以自己的身份说话：\n"
            f"- 像真人在群里发消息，1~3 句，口语化，可以很短；"
            "不要写动作描写，不要在开头加自己的名字；\n"
            "- 可以直接回应任何人的话，用名字称呼对方；可以有情绪、可以不同意、可以接梗；\n"
            "- 不要复述别人刚说过的话，不要总结全场，不要 @ 所有人；\n"
            "- 如果你确实不想说话，只输出「……」。"
        )
        try:
            system = self._chat.compose_system_content(
                speaker, extra_instructions=rules
            )
        except Exception:  # noqa: BLE001 - 上下文组装失败退回纯人格
            system = f"你扮演的角色是「{speaker.name}」。\n{speaker.persona}"

        messages: list[dict] = [{"role": "system", "content": system}]
        for message in history[-_HISTORY_LIMIT:]:
            role = str(message.get("role") or "")
            content = str(message.get("content") or "").strip()
            if not content or role == "system":
                continue
            if role == "user":
                messages.append({"role": "user", "content": f"用户：{content}"})
            elif str(message.get("speaker_id") or "") == speaker.id:
                messages.append({"role": "assistant", "content": content})
            else:
                name = str(message.get("speaker_name") or "某位成员")
                messages.append({"role": "user", "content": f"{name}：{content}"})
        nudge = f"现在轮到你（{speaker.name}）在群里发言。"
        previous = next(
            (
                message
                for message in reversed(history[-_HISTORY_LIMIT:])
                if str(message.get("role") or "") in {"user", "assistant"}
                and str(message.get("speaker_id") or "") != speaker.id
                and str(message.get("content") or "").strip()
            ),
            None,
        )
        if previous is not None:
            who = (
                "用户"
                if str(previous.get("role") or "") == "user"
                else str(previous.get("speaker_name") or "某位成员")
            )
            quote = str(previous.get("content") or "").strip().replace("\n", " ")[:80]
            nudge += f"刚才 {who} 说：「{quote}」，接着这句话往下聊，别重复它。"
        nudge += "请直接输出你要发的那条消息，不要带名字前缀。"
        messages.append({"role": "user", "content": nudge})
        return messages


