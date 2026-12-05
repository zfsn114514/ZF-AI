"""消息附件的存取、文本提取与编码。

为什么单独一个模块
----------------
图片跨 UI、缓存和 OpenAI 兼容的 ``image_url`` 数据段；文本文档则提取
正文后放入用户消息。文件格式解析统一收在这里。

存放策略
--------
图片**不塞进数据库**（base64 一张就几百 KB，历史记录会被撑爆），
而是存到应用缓存目录 ``cache/images/``，数据库里只留一个描述符
（路径 / MIME / 文件名）。组装请求时再读出来编码成 data URL。
"""
from __future__ import annotations

import base64
import logging
import mimetypes
import uuid
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from nexus_ai.core.config import get_app_paths

logger = logging.getLogger(__name__)

__all__ = [
    "ALLOWED_IMAGE_MIME",
    "MAX_IMAGE_BYTES",
    "ImageTooLargeError",
    "UnsupportedImageError",
    "read_text_document",
    "images_dir",
    "save_image",
    "describe_image",
    "attachment_data_url",
    "normalise_attachments",
]

#: 允许的图片类型
ALLOWED_IMAGE_MIME = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}

#: 单张图片大小上限（字节）
MAX_IMAGE_BYTES = 12 * 1024 * 1024


class UnsupportedImageError(ValueError):
    """图片类型不支持。"""


class ImageTooLargeError(ValueError):
    """图片超过大小上限。"""


MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
MAX_DOCUMENT_CHARS = 50000


def read_text_document(path: str | Path) -> str:
    """从常见文本、Word 或 PDF 文件中提取可供模型阅读的纯文本。"""
    target = Path(path)
    if target.stat().st_size > MAX_DOCUMENT_BYTES:
        raise ValueError("文档超过 20 MB，无法作为附件读取")
    suffix = target.suffix.lower()
    if suffix in {".txt", ".md", ".csv", ".json"}:
        raw = target.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("gb18030")
    elif suffix == ".docx":
        try:
            with zipfile.ZipFile(target) as archive:
                info = archive.getinfo("word/document.xml")
                if info.file_size > MAX_DOCUMENT_BYTES:
                    raise ValueError("Word 文档正文超过 20 MB")
                xml = archive.read(info)
            root = ET.fromstring(xml)
        except (KeyError, zipfile.BadZipFile, ET.ParseError) as exc:
            raise ValueError("无法读取此 Word 文档") from exc
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        paragraphs = []
        for paragraph in root.findall(".//w:p", ns):
            line = "".join(node.text or "" for node in paragraph.findall(".//w:t", ns))
            if line.strip():
                paragraphs.append(line)
        text = "\n".join(paragraphs)
    elif suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise ValueError("读取 PDF 需要安装 pypdf 依赖") from exc
        try:
            reader = PdfReader(str(target))
            if reader.is_encrypted:
                raise ValueError("暂不支持加密 PDF")
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        except ValueError:
            raise
        except Exception as exc:  # noqa: BLE001 - PDF 格式错误应显示给用户
            raise ValueError(f"无法读取 PDF：{exc}") from exc
    else:
        raise ValueError("此文件类型暂不支持；可添加图片、TXT、Markdown、CSV、JSON、DOCX 或 PDF")
    text = text.strip()
    if not text:
        raise ValueError("文档中没有可提取的文字")
    if len(text) > MAX_DOCUMENT_CHARS:
        text = text[:MAX_DOCUMENT_CHARS] + "\n（文档已截取前 50,000 个字符）"
    return text


def images_dir() -> Path:
    """图片缓存目录（统一走 ``core.config``，不硬编码路径）。"""
    return get_app_paths().cache_dir / "images"


def save_image(data: bytes, filename: str = "") -> dict[str, Any]:
    """把图片字节存进缓存目录，返回**附件描述符**。

    Args:
        data: 图片原始字节。
        filename: 原始文件名（用于猜 MIME 与显示）。

    Returns:
        ``{"kind": "image", "mime": ..., "name": ..., "path": ...}``。

    Raises:
        UnsupportedImageError: 类型不支持。
        ImageTooLargeError: 超过大小上限。
    """
    if not data:
        raise UnsupportedImageError("图片内容为空")
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageTooLargeError(
            f"图片太大（{len(data) // 1024} KB），上限 {MAX_IMAGE_BYTES // 1024 // 1024} MB"
        )
    mime, _ = mimetypes.guess_type(filename or "")
    mime = mime or "image/png"
    if mime not in ALLOWED_IMAGE_MIME:
        raise UnsupportedImageError(f"不支持的图片类型：{mime or '未知'}")

    directory = images_dir()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{uuid.uuid4().hex[:12]}{ALLOWED_IMAGE_MIME[mime]}"
    target.write_bytes(data)
    return {
        "kind": "image",
        "mime": mime,
        "name": Path(filename).name if filename else target.name,
        "path": str(target),
    }


def describe_image(path: str | Path) -> dict[str, Any]:
    """由磁盘上的图片文件生成描述符。"""
    target = Path(path)
    mime, _ = mimetypes.guess_type(target.name)
    return {
        "kind": "image",
        "mime": mime or "image/png",
        "name": target.name,
        "path": str(target),
    }


def attachment_data_url(attachment: dict[str, Any]) -> str | None:
    """把附件编码成 OpenAI 兼容的 ``data:`` URL。

    读不到文件（被清理 / 路径失效）时返回 ``None``——调用方应跳过该附件，
    而不是让整条消息失败。
    """
    path = str(attachment.get("path") or "")
    if not path:
        return None
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        logger.warning("读取图片附件失败（%s）：%s", path, exc)
        return None
    mime = str(attachment.get("mime") or "image/png")
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def normalise_attachments(raw: Any) -> list[dict[str, Any]]:
    """把任意来源的附件数据整理成统一的描述符列表。"""
    if not raw:
        return []
    if isinstance(raw, dict):
        raw = [raw]
    result: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "image")
        if kind == "text":
            content = str(item.get("content") or "")
            if not content.strip():
                continue
            result.append({
                "kind": "text",
                "name": str(item.get("name") or "文本文件"),
                "content": content[:50000],
            })
            continue
        if kind != "image":
            continue
        path = str(item.get("path") or "")
        if not path:
            continue
        descriptor = {
            "kind": "image",
            "mime": str(item.get("mime") or "image/png"),
            "name": str(item.get("name") or Path(path).name),
            "path": path,
        }
        # 表情包标记：图片只用于界面展示，模型侧用文字说明代替。
        if item.get("meme"):
            descriptor["meme"] = True
            if item.get("category"):
                descriptor["category"] = str(item["category"])
            if item.get("caption"):
                descriptor["caption"] = str(item["caption"])
        result.append(descriptor)
    return result
