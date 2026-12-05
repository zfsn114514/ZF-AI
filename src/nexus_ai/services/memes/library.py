"""表情包资源库：分类标签、随机取图、回复标记过滤。

设计约定
--------
* 图片随源码放在 ``nexus_ai/assets/memes/<分类>/``，标签在 ``tags.json``；
* 每条分类标签包含中文名、使用场景和别名，聊天时以**文字清单**注入
  系统提示，模型据此判断该不该配图、配哪一类；
* 模型只需在回复末尾单独写 ``&&分类&&``，聊天服务会在流式输出阶段把
  标记隐藏、结束时替换成一张随机图片附件。
"""
from __future__ import annotations

import json
import mimetypes
import random
import threading
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "MemeCategory",
    "MemeLibrary",
    "MemeMarkerFilter",
    "get_meme_library",
]

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
_MARKER = "&&"


@dataclass(frozen=True)
class MemeCategory:
    """一个表情分类（标签）。"""

    key: str
    label: str
    description: str
    aliases: tuple[str, ...]
    count: int


class MemeMarkerFilter:
    """从流式文本里隐藏 ``&&分类&&`` 标记。

    * 合法分类的标记被吞掉，并记录到 ``found``；
    * 不是分类名的 ``&&...&&`` 原样输出（避免误吞正文）；
    * 标记被拆到多个 chunk 时，用缓冲区等待闭合。
    """

    def __init__(self, categories: dict[str, MemeCategory]) -> None:
        self._token_map: dict[str, str] = {}
        for key, meta in categories.items():
            self._token_map[key.lower()] = key
            self._token_map[meta.label.lower()] = key
            for alias in meta.aliases:
                self._token_map[alias.lower()] = key
        self._buffer = ""
        self.found: list[str] = []

    def feed(self, delta: str) -> str:
        if not delta:
            return ""
        self._buffer += delta
        out: list[str] = []
        while True:
            start = self._buffer.find(_MARKER)
            if start < 0:
                # 末尾可能有半个标记开端，先扣住一个 '&'
                keep = 1 if self._buffer.endswith("&") else 0
                if keep:
                    out.append(self._buffer[:-1])
                    self._buffer = self._buffer[-1:]
                else:
                    out.append(self._buffer)
                    self._buffer = ""
                break
            out.append(self._buffer[:start])
            rest = self._buffer[start + 2 :]
            end = rest.find(_MARKER)
            if end < 0:
                # 未闭合：标记不可能太长，超了就当作正文
                if len(rest) > 24:
                    out.append(self._buffer[: start + 2])
                    self._buffer = rest
                    continue
                self._buffer = self._buffer[start:]
                break
            token = rest[:end].strip().lower()
            matched = self._token_map.get(token)
            if matched:
                if matched not in self.found:
                    self.found.append(matched)
                self._buffer = rest[end + 2 :]
                continue
            out.append(self._buffer[: start + 2 + end + 2])
            self._buffer = rest[end + 2 :]
        return "".join(out)

    def flush(self) -> str:
        rest, self._buffer = self._buffer, ""
        return rest


class MemeLibrary:
    """表情包目录（只读）。"""

    def __init__(self, root: str | Path | None = None) -> None:
        self._root = Path(root) if root else Path(__file__).resolve().parents[2] / "assets" / "memes"
        self._lock = threading.RLock()
        self._categories: dict[str, MemeCategory] = {}
        self._files: dict[str, list[Path]] = {}
        self._reload()

    # ------------------------------------------------------------------
    def _reload(self) -> None:
        self._categories = {}
        self._files = {}
        tags: dict = {}
        tag_path = self._root / "tags.json"
        try:
            tags = json.loads(tag_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            tags = {}
        raw_categories = tags.get("categories") if isinstance(tags, dict) else {}
        if not isinstance(raw_categories, dict):
            raw_categories = {}

        for folder in sorted(self._root.iterdir()) if self._root.is_dir() else []:
            if not folder.is_dir():
                continue
            files = sorted(
                item
                for item in folder.iterdir()
                if item.is_file() and item.suffix.lower() in _IMAGE_SUFFIXES
            )
            if not files:
                continue
            meta = raw_categories.get(folder.name) or {}
            if not isinstance(meta, dict):
                meta = {}
            label = str(meta.get("label") or folder.name)
            description = str(meta.get("description") or "")
            aliases_raw = meta.get("aliases") or []
            aliases = tuple(
                str(alias).strip()
                for alias in aliases_raw
                if str(alias).strip()
            ) if isinstance(aliases_raw, list) else ()
            self._categories[folder.name] = MemeCategory(
                key=folder.name,
                label=label,
                description=description,
                aliases=aliases,
                count=len(files),
            )
            self._files[folder.name] = files

    # ------------------------------------------------------------------
    @property
    def root(self) -> Path:
        return self._root

    @property
    def categories(self) -> dict[str, MemeCategory]:
        with self._lock:
            return dict(self._categories)

    @property
    def is_empty(self) -> bool:
        with self._lock:
            return not self._files

    def files(self, category: str) -> list[Path]:
        with self._lock:
            return list(self._files.get(category, []))

    def reload(self) -> None:
        with self._lock:
            self._reload()

    # ------------------------------------------------------------------
    def random_image(self, category: str | None = None) -> tuple[str, Path] | None:
        """随机取一张图；``category`` 不存在时退化为全局随机。"""
        with self._lock:
            keys = list(self._files)
            if not keys:
                return None
            if category and category in self._files:
                chosen = category
            else:
                chosen = random.choice(keys)
            return chosen, random.choice(self._files[chosen])

    def descriptor(self, category: str, path: Path | None = None) -> dict | None:
        """生成可直接挂到消息上的表情附件描述符。"""
        meta = self._categories.get(category)
        if meta is None:
            return None
        files = self.files(category)
        if not files:
            return None
        target = Path(path) if path else random.choice(files)
        mime, _ = mimetypes.guess_type(target.name)
        return {
            "kind": "image",
            "mime": mime or "image/png",
            "name": target.name,
            "path": str(target),
            "meme": True,
            "category": category,
            "caption": f"{meta.label}（{category}）",
        }

    def match(self, text: str) -> str:
        """按分类键 / 中文名 / 别名做一次宽松匹配。"""
        cleaned = str(text or "").strip().lower()
        if not cleaned:
            return ""
        with self._lock:
            if cleaned in self._files:
                return cleaned
            for meta in self._categories.values():
                if cleaned in {alias.lower() for alias in meta.aliases}:
                    return meta.key
                if cleaned == meta.label.lower():
                    return meta.key
            for meta in self._categories.values():
                if cleaned in meta.description.lower():
                    return meta.key
        return ""

    def make_filter(self) -> MemeMarkerFilter:
        return MemeMarkerFilter(self.categories)

    # ------------------------------------------------------------------
    def prompt_block(self, *, max_categories: int = 20, max_desc: int = 42) -> str:
        """生成注入系统提示的分类清单（模型据此选图）。"""
        with self._lock:
            if not self._files:
                return ""
            items = list(self._categories.values())[:max_categories]
            lines = [
                "【表情包】你可以在回复的最后单独一行写 &&分类&& 来发一张表情图，"
                "例如 &&happy&&（用户看到的是图片，不会看到这个标记）。",
                "可用分类（分类键 - 中文名：什么时候用）：",
            ]
            for meta in items:
                desc = meta.description
                if len(desc) > max_desc:
                    desc = desc[:max_desc].rstrip("，。；;") + "…"
                lines.append(f"- {meta.key} - {meta.label}：{desc}" if desc else f"- {meta.key} - {meta.label}")
            lines.extend(
                [
                    "使用规则：",
                    "1) 一次回复最多 1 个表情标记，只在语境明确合适时用，不要每条都发；",
                    "2) 标记必须单独成行、只写分类键，不要加解释或括号；",
                    "3) 不要向用户描述这个标记，也不要说“我发了个表情”；",
                    "4) 拿不准就不发。",
                ]
            )
            return "\n".join(lines)


_LIBRARY: MemeLibrary | None = None
_LIBRARY_LOCK = threading.Lock()


def get_meme_library() -> MemeLibrary:
    """进程内共享的表情库（首次访问时扫描目录）。"""
    global _LIBRARY
    with _LIBRARY_LOCK:
        if _LIBRARY is None:
            _LIBRARY = MemeLibrary()
        return _LIBRARY
