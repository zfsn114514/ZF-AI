"""系统剪贴板写入：桌面壳里「复制」按钮的底层实现。"""
from __future__ import annotations

import sys

import pytest

from nexus_ai.services import clipboard


@pytest.mark.skipif(sys.platform != "win32", reason="只在 Windows 上验证真实剪贴板")
def test_win32_roundtrip_keeps_original():
    original = clipboard.get_text()
    try:
        assert clipboard.set_text("ZF AI 复制测试\n第二行") is True
        assert clipboard.get_text() == "ZF AI 复制测试\r\n第二行"
        assert clipboard.set_text("") is True
        assert clipboard.get_text() == ""
    finally:
        clipboard.set_text(original)


@pytest.mark.skipif(sys.platform != "win32", reason="只在 Windows 上验证真实剪贴板")
def test_win32_empty_string_is_allowed():
    original = clipboard.get_text()
    try:
        assert clipboard.set_text("") is True
        assert clipboard.get_text() == ""
    finally:
        clipboard.set_text(original)


def test_returns_false_without_any_tool(monkeypatch):
    monkeypatch.setattr(clipboard.sys, "platform", "linux")
    monkeypatch.setattr(clipboard.shutil, "which", lambda name: None)
    assert clipboard.set_text("x") is False
