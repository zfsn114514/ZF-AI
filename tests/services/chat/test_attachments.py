"""图片附件的回归测试。

覆盖：
* 存图 → 描述符 → 组装成 OpenAI 兼容的 ``image_url`` 段；
* 附件随消息落库并能读回来；
* 不支持图片的模型要给出**可操作**的错误（而不是干巴巴的 500）。
"""
from __future__ import annotations

import struct
import zlib
import zipfile

import pytest

from nexus_ai.services.chat.attachments import (
    ImageTooLargeError,
    UnsupportedImageError,
    attachment_data_url,
    normalise_attachments,
    read_text_document,
    save_image,
)
from nexus_ai.services.chat.client import _status_message
from nexus_ai.services.chat.engine import build_chat_payload_messages
from nexus_ai.ui.viewmodels.interfaces import ChatMessage


def _png(size: int = 8) -> bytes:
    """纯色 PNG（不依赖 Pillow）。"""
    raw = b"".join(b"\x00" + bytes([30, 120, 220] * size) for _ in range(size))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


# ---------------------------------------------------------------------------
# 存取
# ---------------------------------------------------------------------------
def test_save_image_returns_descriptor(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_AI_HOME", str(tmp_path))
    attachment = save_image(_png(), "photo.png")
    assert attachment["kind"] == "image"
    assert attachment["mime"] == "image/png"
    assert attachment["name"] == "photo.png"
    from pathlib import Path

    assert Path(attachment["path"]).is_file()


def test_save_image_rejects_unsupported_type(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_AI_HOME", str(tmp_path))
    with pytest.raises(UnsupportedImageError):
        save_image(b"not an image", "notes.txt")


def test_save_image_rejects_oversized(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_AI_HOME", str(tmp_path))
    with pytest.raises(ImageTooLargeError):
        save_image(b"x" * (13 * 1024 * 1024), "big.png")


def test_data_url_is_base64_png(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_AI_HOME", str(tmp_path))
    attachment = save_image(_png(), "photo.png")
    url = attachment_data_url(attachment)
    assert url is not None
    assert url.startswith("data:image/png;base64,")


def test_data_url_returns_none_for_missing_file(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_AI_HOME", str(tmp_path))
    attachment = save_image(_png(), "photo.png")
    from pathlib import Path

    Path(attachment["path"]).unlink()
    assert attachment_data_url(attachment) is None


def test_normalise_attachments_drops_junk():
    assert normalise_attachments(None) == []
    assert normalise_attachments([{"kind": "audio", "path": "x"}]) == []
    assert normalise_attachments(["not a dict"]) == []
    kept = normalise_attachments([{"kind": "image", "path": "a.png"}])
    assert len(kept) == 1 and kept[0]["path"] == "a.png"
    text = normalise_attachments([{"kind": "text", "name": "notes.txt", "content": "hello"}])
    assert text == [{"kind": "text", "name": "notes.txt", "content": "hello"}]


def test_read_text_document_handles_utf8_and_legacy_chinese(tmp_path):
    utf8 = tmp_path / "notes.txt"
    utf8.write_text("hello", encoding="utf-8")
    assert read_text_document(utf8) == "hello"
    legacy = tmp_path / "legacy.csv"
    legacy.write_bytes("中文内容".encode("gb18030"))
    assert read_text_document(legacy) == "中文内容"


def test_read_docx_extracts_paragraph_text(tmp_path):
    docx = tmp_path / "notes.docx"
    with zipfile.ZipFile(docx, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:p><w:r><w:t>角色设定</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>温柔、耐心。</w:t></w:r></w:p></w:body></w:document>',
        )
    assert read_text_document(docx) == "角色设定\n温柔、耐心。"


# ---------------------------------------------------------------------------
# 请求体
# ---------------------------------------------------------------------------
def test_payload_without_attachment_stays_plain_text(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_AI_HOME", str(tmp_path))
    messages = build_chat_payload_messages(None, [], "你好")
    user = [m for m in messages if m["role"] == "user"][0]
    assert isinstance(user["content"], str)


def test_payload_with_attachment_uses_content_parts(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_AI_HOME", str(tmp_path))
    attachment = save_image(_png(), "photo.png")
    messages = build_chat_payload_messages(
        None, [], "这是什么？", attachments=[attachment]
    )
    user = [m for m in messages if m["role"] == "user"][0]
    assert isinstance(user["content"], list)
    kinds = [part["type"] for part in user["content"]]
    assert kinds == ["text", "image_url"]
    assert user["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_payload_with_text_file_includes_file_content(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_AI_HOME", str(tmp_path))
    messages = build_chat_payload_messages(
        None, [], "总结一下", attachments=[{
            "kind": "text", "name": "notes.txt", "content": "今天完成了项目。"
        }]
    )
    user = [m for m in messages if m["role"] == "user"][0]
    assert isinstance(user["content"], str)
    assert "notes.txt" in user["content"]
    assert "今天完成了项目。" in user["content"]


def test_payload_does_not_duplicate_current_user_message(tmp_path, monkeypatch):
    """历史里最后一条就是本次要发的内容时，不能再追加一遍。"""
    monkeypatch.setenv("NEXUS_AI_HOME", str(tmp_path))
    text = "这张图是什么？"
    history = [ChatMessage(id="u1", role="user", content=text)]
    messages = build_chat_payload_messages(None, history, text)
    user_messages = [m for m in messages if m["role"] == "user"]
    assert len(user_messages) == 1


# ---------------------------------------------------------------------------
# 错误可操作性
# ---------------------------------------------------------------------------
def test_multimodal_error_is_actionable():
    message = _status_message(
        500,
        '{"error":{"message":"image input is not supported - hint: provide mmproj"}}',
    )
    assert "不支持图片" in message
    assert "qwen2.5vl" in message or "视觉" in message


def test_model_not_found_error_is_actionable():
    message = _status_message(404, '{"error":"model not found"}')
    assert "模型不存在" in message
