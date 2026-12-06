"""桌面新界面（Tauri / WebView）用的 JSON API。

与网页聊天共用同一个 :class:`WebChatServer` 进程和同一份服务实例，
因此这里读到的角色、历史、日记、记忆与桌面端完全一致。

路由全部挂在 ``/api/v2`` 下，返回结构稳定、字段扁平，方便前端直接渲染。
"""
from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime
from typing import Any, Callable

logger = logging.getLogger(__name__)

__all__ = ["ApiV2"]


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _text(value: Any, default: str = "") -> str:
    return str(value) if value is not None else default


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _persona_text(raw: str) -> str:
    """结构化人格存的是 JSON，展示时拼成一段可读文字。"""
    text = (raw or "").strip()
    if not text.startswith("{"):
        return text
    try:
        data = json.loads(text)
    except ValueError:
        return text
    if not isinstance(data, dict):
        return text
    parts = []
    for key in ("identity", "background", "speech_style"):
        value = str(data.get(key) or "").strip()
        if value:
            parts.append(value)
    for key in ("values", "quirks", "taboos"):
        values = data.get(key)
        if isinstance(values, list) and values:
            parts.append("、".join(str(v) for v in values))
    return "；".join(parts) or text


class ApiV2:
    """把 ``/api/v2/...`` 请求翻译成服务层调用。"""

    def __init__(self, handler: Any) -> None:
        self.h = handler
        self.app = handler.app

    # ------------------------------------------------------------------
    # 基础设施
    # ------------------------------------------------------------------
    @property
    def services(self) -> Any:
        return getattr(self.app, "_services", None)

    def _svc(self, name: str) -> Any:
        return getattr(self.services, name, None)

    def _ok(self, payload: Any = None, status: int = 200) -> None:
        body = {"ok": True}
        if isinstance(payload, dict):
            body.update(payload)
        elif payload is not None:
            body["data"] = payload
        self.h._send_json(body, status)

    def _err(self, message: str, status: int = 400) -> None:
        self.h._send_json({"ok": False, "error": message}, status)

    def _body(self) -> dict[str, Any]:
        return self.h._read_json()

    # ------------------------------------------------------------------
    # 序列化
    # ------------------------------------------------------------------
    def _media(self, path: str) -> str:
        if not path:
            return ""
        return self.app.media_url(path)

    def _character(self, c: Any) -> dict[str, Any]:
        cid = _text(getattr(c, "id", ""))
        relationship = {}
        try:
            rels = self._svc("relationship")
            if rels is not None and hasattr(rels, "get_with_user"):
                rel = rels.get_with_user(cid)
                relationship = {
                    "affinity": round(_num(getattr(rel, "affinity", 0)), 3),
                    "trust": round(_num(getattr(rel, "trust", 0)), 3),
                    "stage": _text(getattr(rel, "stage", "stranger")),
                    "interactions": int(_num(getattr(rel, "interactions", 0))),
                }
        except Exception:  # noqa: BLE001 - 关系不可用不影响角色列表
            relationship = {}
        stats = {"messages": 0, "memories": 0, "journals": 0}
        try:
            chat = self._svc("chat")
            history = chat.get_history(cid) if chat is not None else []
            stats["messages"] = len(list(history or []))
        except Exception:  # noqa: BLE001
            pass
        try:
            memory = self._svc("memory")
            if memory is not None:
                stats["memories"] = int(memory.count(cid))
        except Exception:  # noqa: BLE001
            pass
        try:
            journal = self._svc("journal")
            if journal is not None:
                stats["journals"] = len(list(journal.list_entries(cid, limit=200)))
        except Exception:  # noqa: BLE001
            pass
        return {
            "id": cid,
            "name": _text(getattr(c, "name", "")) or "未命名角色",
            "persona": _persona_text(_text(getattr(c, "persona", ""))),
            "greeting": _text(getattr(c, "greeting", "")),
            "tags": [str(t) for t in (getattr(c, "tags", None) or [])],
            "avatar_color": _text(getattr(c, "avatar_color", "")),
            "avatar_url": self._media(_text(getattr(c, "avatar_path", ""))),
            "model_id": _text(getattr(c, "model_id", "")),
            "voice_name": _text(getattr(c, "voice_name", "")),
            "created_at": _text(getattr(c, "created_at", "")),
            "updated_at": _text(getattr(c, "updated_at", "")),
            "relationship": relationship,
            "stats": stats,
        }

    def _memory(self, m: Any) -> dict[str, Any]:
        return {
            "id": _text(getattr(m, "id", "")),
            "character_id": _text(getattr(m, "character_id", "")),
            "content": _text(getattr(m, "content", "")),
            "kind": _text(getattr(m, "kind", "fact")) or "fact",
            "importance": round(_num(getattr(m, "importance", 0.5), 0.5), 2),
            "source": _text(getattr(m, "source", "manual")) or "manual",
            "created_at": _text(getattr(m, "created_at", "")),
            "updated_at": _text(getattr(m, "updated_at", "")),
        }

    def _journal(self, e: Any) -> dict[str, Any]:
        return {
            "id": _text(getattr(e, "id", "")),
            "character_id": _text(getattr(e, "character_id", "")),
            "date": _text(getattr(e, "entry_date", "")) or _text(getattr(e, "date", "")),
            "content": _text(getattr(e, "content", "")),
            "mood": _text(getattr(e, "mood", "calm")) or "calm",
            "source": _text(getattr(e, "source", "auto")) or "auto",
            "created_at": _text(getattr(e, "created_at", "")),
            "updated_at": _text(getattr(e, "updated_at", "")),
        }

    def _message(self, m: Any) -> dict[str, Any]:
        attachments = []
        for attachment in getattr(m, "attachments", []) or []:
            if not isinstance(attachment, dict):
                continue
            if attachment.get("kind", "image") != "image":
                continue
            path = _text(attachment.get("path", ""))
            if not path:
                continue
            attachments.append(
                {
                    "name": _text(attachment.get("name", "图片"), "图片"),
                    "url": self._media(path),
                    "meme": bool(attachment.get("meme")),
                }
            )
        return {
            "id": _text(getattr(m, "id", "")),
            "role": _text(getattr(m, "role", "assistant"), "assistant"),
            "content": _text(getattr(m, "content", "")),
            "timestamp": _text(getattr(m, "timestamp", "")),
            "thinking": _text(getattr(m, "thinking", "")),
            "error": _text(getattr(m, "error", "")),
            "attachments": attachments,
        }

    # ------------------------------------------------------------------
    # 路由
    # ------------------------------------------------------------------
    def dispatch(self, method: str, path: str, query: dict[str, list[str]]) -> bool:
        """处理请求；返回 False 表示不是 v2 路由。"""
        if not path.startswith("/api/v2"):
            return False
        sub = path[len("/api/v2") :].strip("/")
        parts = [p for p in sub.split("/") if p]
        try:
            return self._route(method, parts, query)
        except Exception as exc:  # noqa: BLE001 - API 层兜底，别让线程 500 静默
            logger.warning("API v2 失败（%s %s）：%s", method, path, exc, exc_info=True)
            self._err(f"{type(exc).__name__}: {exc}", 500)
            return True

    def _route(
        self, method: str, parts: list[str], query: dict[str, list[str]]
    ) -> bool:
        if not parts:
            self._ok({"service": "nexus-api", "version": 2})
            return True
        head = parts[0]
        table: dict[str, dict[str, Callable[..., None]]] = {
            "meta": {"GET": lambda: self._meta()},
            "characters": {
                "GET": lambda: self._characters_list(),
                "POST": lambda: self._character_save(parts[1] if len(parts) > 1 else ""),
                "DELETE": lambda: self._character_delete(parts[1] if len(parts) > 1 else ""),
                "PATCH": lambda: self._character_save(parts[1] if len(parts) > 1 else ""),
            },
            "journal": {
                "GET": lambda: self._journal_list(query),
                "POST": lambda: self._journal_add(),
                "DELETE": lambda: self._journal_delete(parts[1] if len(parts) > 1 else ""),
            },
            "memories": {
                "GET": lambda: self._memories_list(query),
                "POST": lambda: self._memory_add(),
                "PATCH": lambda: self._memory_update(parts[1] if len(parts) > 1 else ""),
                "DELETE": lambda: self._memory_delete(parts[1] if len(parts) > 1 else ""),
            },
            "timeline": {"GET": lambda: self._timeline(query)},
            "groups": {
                "GET": lambda: self._groups_get(parts),
                "POST": lambda: self._group_create(),
                "PATCH": lambda: self._group_update(parts[1] if len(parts) > 1 else ""),
                "DELETE": lambda: self._group_delete(parts[1] if len(parts) > 1 else ""),
            },
            "settings": {
                "GET": lambda: self._settings_get(),
                "PUT": lambda: self._settings_put(),
            },
            "providers": {
                "GET": lambda: self._providers(),
                "POST": lambda: self._provider_post(parts[1] if len(parts) > 1 else ""),
                "DELETE": lambda: self._provider_delete(parts[1] if len(parts) > 1 else ""),
            },
            "memes": {"GET": lambda: self._memes(query)},
            "update": {
                "GET": lambda: self._update_check(),
                "POST": lambda: self._update_open(parts[1] if len(parts) > 1 else ""),
            },
            "clipboard": {
                "POST": lambda: self._clipboard_write(),
            },
            "voice": {
                "GET": lambda: self._voice_status(),
                "POST": lambda: self._voice_action(parts[1] if len(parts) > 1 else "start"),
            },
            "dictate": {
                "GET": lambda: self._dictate_status(),
                "POST": lambda: self._dictate_action(parts[1] if len(parts) > 1 else "start"),
            },
            "tts": {
                "POST": lambda: self._tts_speak(),
                "GET": lambda: self._tts_progress(),
            },
        }
        handlers = table.get(head)
        if not handlers:
            return False
        action = handlers.get(method) or handlers.get("GET" if method == "HEAD" else "")
        if action is None:
            self._err(f"不支持的方法：{method}", 405)
            return True
        action()
        return True

    # ------------------------------------------------------------------
    # meta
    # ------------------------------------------------------------------
    def _meta(self) -> None:
        import nexus_ai

        characters = []
        svc = self._svc("characters")
        if svc is not None:
            try:
                characters = [self._character(c) for c in svc.list_characters()]
            except Exception:  # noqa: BLE001
                characters = []
        status = self.app.status()
        return self._ok(
            {
                "app": {
                    "name": "ZF AI",
                    "version": _text(getattr(nexus_ai, "__version__", "")),
                    "today": datetime.now().strftime("%Y-%m-%d"),
                },
                "web": {
                    "running": status["running"],
                    "port": status["port"],
                    "token_required": status["token_required"],
                },
                "characters": characters,
            }
        )

    # ------------------------------------------------------------------
    # 角色
    # ------------------------------------------------------------------
    def _characters_list(self) -> None:
        svc = self._svc("characters")
        if svc is None:
            return self._err("角色服务不可用", 503)
        items = [self._character(c) for c in svc.list_characters()]
        self._ok({"characters": items})

    def _character_delete(self, character_id: str) -> None:
        if not character_id:
            return self._err("缺少角色 id")
        svc = self._svc("characters")
        if svc is None:
            return self._err("角色服务不可用", 503)
        svc.delete_character(character_id)
        self._ok({"deleted": character_id})

    def _character_save(self, character_id: str) -> None:
        from nexus_ai.core.models import Character

        svc = self._svc("characters")
        if svc is None:
            return self._err("角色服务不可用", 503)
        data = self._body()
        cid = character_id or _text(data.get("id", ""))
        existing = None
        if cid:
            existing = svc.get_character(cid)
        if existing is None:
            if not _text(data.get("name", "")).strip():
                return self._err("角色名不能为空")
            existing = Character(
                id=cid or uuid.uuid4().hex,
                name="",
                created_at=_now_iso(),
            )
        name = _text(data.get("name", getattr(existing, "name", ""))).strip()
        if not name:
            return self._err("角色名不能为空")
        fields = {
            "name": name,
            "persona": _text(data.get("persona", getattr(existing, "persona", ""))),
            "greeting": _text(data.get("greeting", getattr(existing, "greeting", ""))),
            "avatar_color": _text(
                data.get("avatar_color", getattr(existing, "avatar_color", ""))
            ),
            "model_id": _text(data.get("model_id", getattr(existing, "model_id", ""))),
        }
        if "tags" in data and isinstance(data["tags"], list):
            fields["tags"] = [str(t) for t in data["tags"]][:12]
        for key, value in fields.items():
            setattr(existing, key, value)
        existing.updated_at = _now_iso()
        saved = svc.save_character(existing)
        self._ok({"character": self._character(saved or existing)})

    # ------------------------------------------------------------------
    # 日记
    # ------------------------------------------------------------------
    def _journal_list(self, query: dict[str, list[str]]) -> None:
        character_id = (query.get("character_id") or [""])[0]
        limit = int((query.get("limit") or ["60"])[0] or 60)
        svc = self._svc("journal")
        if svc is None:
            return self._err("日记服务不可用", 503)
        if not character_id:
            return self._err("缺少 character_id")
        entries = [self._journal(e) for e in svc.list_entries(character_id, limit=limit)]
        self._ok({"entries": entries})

    def _journal_add(self) -> None:
        data = self._body()
        character_id = _text(data.get("character_id", ""))
        content = _text(data.get("content", "")).strip()
        svc = self._svc("journal")
        if svc is None:
            return self._err("日记服务不可用", 503)
        if not character_id or not content:
            return self._err("缺少角色或内容")
        entry = svc.add_manual(character_id, content)
        self._ok({"entry": self._journal(entry)})

    def _journal_delete(self, entry_id: str) -> None:
        svc = self._svc("journal")
        if svc is None:
            return self._err("日记服务不可用", 503)
        if not entry_id:
            return self._err("缺少日记 id")
        svc.delete_entry(entry_id)
        self._ok({"deleted": entry_id})

    # ------------------------------------------------------------------
    # 记忆
    # ------------------------------------------------------------------
    def _memories_list(self, query: dict[str, list[str]]) -> None:
        character_id = (query.get("character_id") or [""])[0]
        keyword = (query.get("q") or [""])[0].strip()
        svc = self._svc("memory")
        if svc is None:
            return self._err("记忆服务不可用", 503)
        if not character_id:
            return self._err("缺少 character_id")
        rows = (
            svc.search(character_id, keyword)
            if keyword
            else svc.list_memories(character_id)
        )
        items = [self._memory(m) for m in rows]
        stats = {}
        try:
            stats = dict(svc.get_stats(character_id))
        except Exception:  # noqa: BLE001
            stats = {"total": len(items)}
        self._ok({"memories": items, "stats": stats})

    def _memory_add(self) -> None:
        data = self._body()
        svc = self._svc("memory")
        if svc is None:
            return self._err("记忆服务不可用", 503)
        character_id = _text(data.get("character_id", ""))
        content = _text(data.get("content", "")).strip()
        if not character_id or not content:
            return self._err("缺少角色或内容")
        memory = svc.add_memory(
            character_id,
            content,
            kind=_text(data.get("kind", "fact")) or "fact",
            importance=_num(data.get("importance", 0.5), 0.5),
        )
        self._ok({"memory": self._memory(memory)})

    def _memory_update(self, memory_id: str) -> None:
        svc = self._svc("memory")
        if svc is None:
            return self._err("记忆服务不可用", 503)
        data = self._body()
        memory = svc.update_memory(
            memory_id,
            content=_text(data["content"]) if "content" in data else None,
            kind=_text(data["kind"]) if "kind" in data else None,
            importance=_num(data["importance"]) if "importance" in data else None,
        )
        self._ok({"memory": self._memory(memory)})

    def _memory_delete(self, memory_id: str) -> None:
        svc = self._svc("memory")
        if svc is None:
            return self._err("记忆服务不可用", 503)
        svc.delete_memory(memory_id)
        self._ok({"deleted": memory_id})

    # ------------------------------------------------------------------
    # 时间线
    # ------------------------------------------------------------------
    def _timeline(self, query: dict[str, list[str]]) -> None:
        character_id = (query.get("character_id") or [""])[0]
        if not character_id:
            return self._err("缺少 character_id")
        events: list[dict[str, Any]] = []
        sim = self._svc("simulation")
        if sim is not None and hasattr(sim, "list_events"):
            try:
                for e in sim.list_events(character_id, limit=80):
                    events.append(
                        {
                            "id": _text(getattr(e, "id", "")),
                            "kind": "event",
                            "event_kind": _text(getattr(e, "kind", "activity")) or "activity",
                            "at": _text(getattr(e, "event_at", "")),
                            "title": _text(getattr(e, "summary", "")) or "生活片段",
                            "detail": "",
                        }
                    )
            except Exception:  # noqa: BLE001
                pass
        journal = self._svc("journal")
        if journal is not None:
            try:
                for entry in journal.list_entries(character_id, limit=60):
                    events.append(
                        {
                            "id": _text(getattr(entry, "id", "")),
                            "kind": "journal",
                            "at": _text(getattr(entry, "entry_date", "")),
                            "title": "写下了日记",
                            "detail": _text(getattr(entry, "content", ""))[:160],
                            "mood": _text(getattr(entry, "mood", "calm")),
                        }
                    )
            except Exception:  # noqa: BLE001
                pass
        rel = {}
        try:
            rels = self._svc("relationship")
            if rels is not None:
                item = rels.get_with_user(character_id)
                rel = {
                    "affinity": round(_num(getattr(item, "affinity", 0)), 3),
                    "trust": round(_num(getattr(item, "trust", 0)), 3),
                    "stage": _text(getattr(item, "stage", "stranger")),
                    "interactions": int(_num(getattr(item, "interactions", 0))),
                    "last_interaction": _text(getattr(item, "last_interaction", "")),
                }
        except Exception:  # noqa: BLE001
            rel = {}
        events.sort(key=lambda e: e.get("at", ""), reverse=True)
        self._ok({"events": events, "relationship": rel})

    # ------------------------------------------------------------------
    # 群聊
    # ------------------------------------------------------------------
    def _group_service(self) -> Any:
        return getattr(self.app, "group_service", None)

    def _group_payload(self, group: Any) -> Any:
        """群聊出口：给成员补上头像地址（群服务本身不知道 HTTP 路径）。"""
        if not isinstance(group, dict):
            return group
        characters = None
        try:
            characters = self._svc("characters")
        except Exception:  # noqa: BLE001
            characters = None
        members: list[dict[str, Any]] = []
        for raw in group.get("members") or []:
            member = dict(raw)
            url = ""
            if characters is not None:
                try:
                    character = characters.get_character(str(member.get("id", "")))
                except Exception:  # noqa: BLE001
                    character = None
                if character is not None:
                    url = self._media(_text(getattr(character, "avatar_path", "")))
            member["avatar_url"] = url
            members.append(member)
        return {**group, "members": members}

    def _groups_get(self, parts: list[str]) -> None:
        svc = self._group_service()
        if svc is None:
            return self._err("群聊服务不可用", 503)
        if len(parts) == 1:
            self._ok({"groups": [self._group_payload(g) for g in svc.list_groups()]})
            return
        group_id = parts[1]
        if len(parts) >= 3 and parts[2] == "messages":
            messages = [svc.message_payload(m) for m in svc.history(group_id)]
            self._ok({"messages": messages})
            return
        group = svc.get_group(group_id)
        if group is None:
            return self._err("群聊不存在", 404)
        self._ok({"group": self._group_payload(group)})

    def _group_create(self) -> None:
        svc = self._group_service()
        if svc is None:
            return self._err("群聊服务不可用", 503)
        data = self._body()
        try:
            group = svc.create_group(
                _text(data.get("name", "")), data.get("member_ids") or []
            )
        except ValueError as exc:
            return self._err(str(exc))
        self._ok({"group": self._group_payload(group)})

    def _group_update(self, group_id: str) -> None:
        svc = self._group_service()
        if svc is None:
            return self._err("群聊服务不可用", 503)
        if not group_id:
            return self._err("缺少群聊 id")
        data = self._body()
        try:
            group = svc.update_group(
                group_id,
                name=_text(data["name"]) if "name" in data else None,
                member_ids=data.get("member_ids") if "member_ids" in data else None,
            )
        except ValueError as exc:
            return self._err(str(exc))
        self._ok({"group": self._group_payload(group)})

    def _group_delete(self, group_id: str) -> None:
        svc = self._group_service()
        if svc is None:
            return self._err("群聊服务不可用", 503)
        if not group_id:
            return self._err("缺少群聊 id")
        svc.delete_group(group_id)
        self._ok({"deleted": group_id})

    # ------------------------------------------------------------------
    # 设置 / Provider
    # ------------------------------------------------------------------
    def _settings_get(self) -> None:
        from nexus_ai.services.settings import SETTING_GROUPS
        from nexus_ai.services.settings.schema import all_defaults, describe

        svc = self._svc("settings")
        if svc is None:
            return self._err("设置服务不可用", 503)
        values = dict(all_defaults())
        try:
            values.update(dict(svc.all_settings()))
        except Exception:  # noqa: BLE001
            pass
        groups = [
            {"key": key, "label": label, "keys": list(keys)}
            for key, label, keys in SETTING_GROUPS
        ]
        backend = ""
        try:
            raw = getattr(svc, "backend_name", "")
            backend = _text(raw() if callable(raw) else raw)
        except Exception:  # noqa: BLE001
            backend = ""
        self._ok(
            {
                "values": values,
                "schema": describe(),
                "groups": groups,
                "backend": backend,
            }
        )

    def _settings_put(self) -> None:
        from nexus_ai.services.settings.schema import validate

        svc = self._svc("settings")
        if svc is None:
            return self._err("设置服务不可用", 503)
        data = self._body()
        values = data.get("values")
        if not isinstance(values, dict):
            return self._err("values 必须是对象")
        applied, notes = {}, []
        for key, raw in values.items():
            result = validate(str(key), raw)
            if result.reason:
                notes.append(f"{key}: {result.reason}")
            try:
                svc.set(str(key), result.value)
                applied[str(key)] = result.value
            except Exception as exc:  # noqa: BLE001 - 单键失败不影响其它
                notes.append(f"{key}: 写入失败 {exc}")
        try:
            flush = getattr(svc, "flush", None)
            if callable(flush):
                flush()
        except Exception:  # noqa: BLE001
            pass
        # 语音设置改完立即影响下一次开始，不必重启应用。
        voice = self._svc("voice")
        if voice is not None:
            for name in ("refresh_asr", "refresh_tts"):
                refresh = getattr(voice, name, None)
                if callable(refresh):
                    try:
                        refresh()
                    except Exception:  # noqa: BLE001
                        pass
        self._ok({"applied": applied, "notes": notes})

    # ------------------------------------------------------------------
    # 表情包
    # ------------------------------------------------------------------
    def _memes(self, query: dict[str, list[str]]) -> None:
        """不带 category 返回分类清单；带 category 返回该分类的图片（可直接预览/选择）。"""
        try:
            from nexus_ai.services.memes import get_meme_library

            library = get_meme_library()
        except Exception as exc:  # noqa: BLE001
            return self._err(f"表情包不可用：{type(exc).__name__}: {exc}", 503)

        category = (query.get("category") or [""])[0].strip()
        if not category:
            items = [
                {
                    "key": meta.key,
                    "label": meta.label,
                    "count": meta.count,
                    "description": meta.description,
                }
                for meta in library.categories.values()
            ]
            return self._ok({"categories": items})

        meta = library.categories.get(category)
        if meta is None:
            return self._err("表情分类不存在", 404)
        images = [
            {"name": path.name, "url": self._media(str(path))}
            for path in library.files(category)
        ]
        self._ok(
            {
                "category": {
                    "key": meta.key,
                    "label": meta.label,
                    "count": meta.count,
                },
                "images": images,
            }
        )

    #: 允许的 Provider 类型（与经典界面下拉一致）。
    _PROVIDER_TYPES = ("openai_compatible", "ollama", "custom")

    @staticmethod
    def _provider_payload(p: Any) -> dict[str, Any]:
        """序列化 Provider；**绝不把 api_key 回传给前端**。"""
        return {
            "id": _text(getattr(p, "id", "")),
            "name": _text(getattr(p, "name", "")),
            "type": _text(getattr(p, "provider_type", "")),
            "base_url": _text(getattr(p, "base_url", "")),
            "model_id": _text(getattr(p, "model_id", "")),
            "enabled": bool(getattr(p, "enabled", True)),
            "has_key": bool(_text(getattr(p, "api_key", ""))),
        }

    def _providers(self) -> None:
        svc = self._svc("providers")
        if svc is None:
            return self._err("模型服务不可用", 503)
        items = []
        try:
            items = [self._provider_payload(p) for p in svc.list_providers()]
        except Exception:  # noqa: BLE001
            items = []
        self._ok({"providers": items})

    def _provider_config(self, data: dict[str, Any], existing: Any = None) -> Any:
        """把前端 JSON 组装成 ProviderConfig；空 api_key 表示"不改动原密钥"。"""
        from nexus_ai.core.models import ProviderConfig

        base_url = _text(
            data.get("base_url", getattr(existing, "base_url", "") if existing else "")
        ).strip().rstrip("/")
        provider_type = _text(
            data.get("type")
            or data.get("provider_type")
            or (getattr(existing, "provider_type", "") if existing else "")
            or "openai_compatible"
        ).strip()
        if provider_type not in self._PROVIDER_TYPES:
            provider_type = "openai_compatible"
        name = _text(data.get("name", "")).strip() or (
            getattr(existing, "name", "") if existing else ""
        ) or "模型服务"
        model_id = _text(data.get("model_id", "")).strip() or (
            getattr(existing, "model_id", "") if existing else ""
        )

        if "api_key" in data:
            raw_key = data.get("api_key")
            api_key = "" if raw_key is None else str(raw_key).strip()
            # 编辑时留空 = 保留原来的密钥（前端拿不到明文，不能要求重填）
            if not api_key and existing is not None:
                api_key = _text(getattr(existing, "api_key", ""))
        else:
            api_key = _text(getattr(existing, "api_key", "")) if existing else ""

        enabled = data.get("enabled")
        enabled = True if enabled is None else bool(enabled)
        config_id = _text(data.get("id", "")).strip() or (
            getattr(existing, "id", "") if existing else ""
        )
        return ProviderConfig(
            id=config_id,
            name=name,
            provider_type=provider_type,
            base_url=base_url,
            api_key=api_key,
            model_id=model_id,
            enabled=enabled,
        )

    def _provider_post(self, action: str) -> None:
        action = (action or "").strip().lower()
        if action in ("", "save"):
            return self._provider_save()
        if action == "scan":
            return self._provider_scan()
        if action == "test":
            return self._provider_test()
        if action == "detect":
            return self._provider_detect()
        self._err(f"未知的模型服务操作：{action}", 404)

    def _provider_save(self) -> None:
        svc = self._svc("providers")
        if svc is None:
            return self._err("模型服务不可用", 503)
        data = self._body()
        pid = _text(data.get("id", "")).strip()
        existing = None
        if pid:
            try:
                existing = next(
                    (p for p in svc.list_providers() if _text(getattr(p, "id", "")) == pid),
                    None,
                )
            except Exception:  # noqa: BLE001
                existing = None
        config = self._provider_config(data, existing)
        if not config.base_url:
            return self._err("请填写接口地址（OpenAI 兼容地址要写到 /v1）")
        try:
            saved = svc.save_provider(config)
        except Exception as exc:  # noqa: BLE001 - 保存失败要把原因回给界面
            return self._err(f"保存失败：{type(exc).__name__}: {exc}", 500)
        self._ok({"provider": self._provider_payload(saved)})

    def _provider_scan(self) -> None:
        """真的请求该地址的 /models，返回服务端实际拥有的模型。"""
        svc = self._svc("providers")
        if svc is None:
            return self._err("模型服务不可用", 503)
        config = self._provider_config(self._body())
        if not config.base_url:
            return self._err("请先填写接口地址，再扫描模型")
        try:
            models = svc.fetch_models(config, timeout=8.0)
        except Exception as exc:  # noqa: BLE001 - ProviderProbeError 带可读原因
            message = getattr(exc, "message", "") or f"{type(exc).__name__}: {exc}"
            return self._err(f"扫描失败：{message}", 400)
        from nexus_ai.services.providers.service import pick_default_model

        self._ok(
            {
                "models": list(models),
                "count": len(models),
                "suggested": pick_default_model(models),
            }
        )

    def _provider_test(self) -> None:
        """同步等待一次真实探活（前端按钮转圈，最多 20 秒）。"""
        svc = self._svc("providers")
        if svc is None:
            return self._err("模型服务不可用", 503)
        config = self._provider_config(self._body())
        if not config.base_url:
            return self._err("请先填写接口地址，再测试连接")
        box: dict[str, Any] = {}
        done = threading.Event()

        def _collect(result: Any) -> None:
            box["result"] = result
            done.set()

        try:
            svc.test_connection(config, _collect)
        except Exception as exc:  # noqa: BLE001
            return self._err(f"连接测试失败：{type(exc).__name__}: {exc}", 500)
        if not done.wait(20):
            return self._err("连接测试超时（20 秒），请检查地址与服务状态", 504)
        result = box.get("result")
        self._ok(
            {
                "test": {
                    "ok": bool(getattr(result, "ok", False)),
                    "message": _text(getattr(result, "message", "")),
                    "latency_ms": round(_num(getattr(result, "latency_ms", 0)), 1),
                    "models": list(getattr(result, "model_list", []) or []),
                    "cancelled": bool(getattr(result, "cancelled", False)),
                }
            }
        )

    def _provider_detect(self) -> None:
        """探测本机正在运行的模型服务（LM Studio / Ollama / llama.cpp）。"""
        svc = self._svc("providers")
        if svc is None:
            return self._err("模型服务不可用", 503)
        try:
            servers = svc.detect_local_servers(timeout=2.0)
        except Exception as exc:  # noqa: BLE001
            return self._err(f"探测失败：{type(exc).__name__}: {exc}", 500)
        self._ok(
            {
                "servers": [
                    {
                        "name": _text(getattr(s, "name", "")),
                        "type": _text(getattr(s, "provider_type", "openai_compatible")),
                        "base_url": _text(getattr(s, "base_url", "")),
                        "models": list(getattr(s, "models", ()) or ()),
                        "requires_api_key": bool(getattr(s, "requires_api_key", False)),
                    }
                    for s in servers
                ]
            }
        )

    def _provider_delete(self, provider_id: str) -> None:
        svc = self._svc("providers")
        if svc is None:
            return self._err("模型服务不可用", 503)
        if not provider_id:
            return self._err("缺少 Provider id")
        deleter = getattr(svc, "delete_provider", None)
        if not callable(deleter):
            return self._err("当前版本不支持删除模型服务", 501)
        try:
            deleted = bool(deleter(provider_id))
        except Exception as exc:  # noqa: BLE001
            return self._err(f"删除失败：{type(exc).__name__}: {exc}", 500)
        if not deleted:
            return self._err("没有找到这条模型服务", 404)
        self._ok({"deleted": provider_id})

    # ------------------------------------------------------------------
    # 检查更新
    # ------------------------------------------------------------------
    def _update_check(self) -> None:
        import nexus_ai

        from nexus_ai.services.update import check_for_update

        self._ok(
            check_for_update(
                _text(getattr(nexus_ai, "__version__", "")),
            )
        )

    def _update_open(self, action: str) -> None:
        from nexus_ai.services.update import open_external_url

        if action != "open":
            return self._err("未知的更新操作", 404)
        data = self._body()
        url = _text(data.get("url", "")).strip()
        if not url:
            return self._err("缺少下载地址")
        try:
            open_external_url(url)
        except Exception as exc:  # noqa: BLE001 - 打开浏览器失败要回传给前端
            return self._err(f"打开下载页失败：{exc}")
        self._ok({"opened": url})

    def _clipboard_write(self) -> None:
        """桌面壳里 ``navigator.clipboard`` 常被裁掉，改由后端写系统剪贴板。"""
        from nexus_ai.services.clipboard import set_text

        data = self._body()
        text = data.get("text")
        if not isinstance(text, str):
            return self._err("text 必须是字符串")
        if not set_text(text):
            return self._err("写系统剪贴板失败（可能被其它程序占用）", 500)
        self._ok({"length": len(text)})

    # ------------------------------------------------------------------
    # 实时语音（复用本机 RealtimeVoiceSession，网页只是遥控器 + 字幕）
    # ------------------------------------------------------------------
    def _voice_status(self) -> None:
        self._ok(self.app.voice_bridge.status())

    def _voice_action(self, action: str) -> None:
        bridge = self.app.voice_bridge
        if action in ("", "status"):
            return self._ok(bridge.status())
        if action == "start":
            data = self._body()
            return self._ok(bridge.start(_text(data.get("character_id", ""))))
        if action == "stop":
            return self._ok(bridge.stop())
        if action in ("mute", "cancel"):
            return self._ok(bridge.cancel_reply())
        if action == "launch":
            return self._ok(bridge.launch_local_model())
        return self._err(f"未知的语音操作：{action}", 404)

    # ------------------------------------------------------------------
    # 输入框麦克风（一次性听写，只回填输入框，不自动发送）
    # ------------------------------------------------------------------
    def _dictate_status(self) -> None:
        self._ok(self.app.dictation.status())

    def _dictate_action(self, action: str) -> None:
        bridge = self.app.dictation
        if action in ("", "status"):
            return self._ok(bridge.status())
        if action == "start":
            return self._ok(bridge.start())
        if action in ("stop", "finish"):
            return self._ok(bridge.stop())
        return self._err(f"未知的听写操作：{action}", 404)

    # ------------------------------------------------------------------
    # 朗读（气泡右侧喇叭）
    # ------------------------------------------------------------------
    def _tts_speak(self) -> None:
        data = self._body()
        text = _text(data.get("text", ""))
        character_id = _text(data.get("character_id", ""))
        result = self.app.dictation.speak_text(text, character_id)
        if result.get("ok"):
            return self._ok(result)
        return self._err(str(result.get("error") or "朗读失败"))

    def _tts_progress(self) -> None:
        """气泡朗读的进度：界面轮询它画「生成中 2/4」和进度条。"""
        return self._ok(self.app.dictation.speak_progress())
