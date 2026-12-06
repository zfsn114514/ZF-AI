"""把文本写进系统剪贴板（给内嵌 WebView 的「复制」按钮用）。

为什么不用浏览器 API：桌面端跑在 QtWebEngine / WebView2 里，
``navigator.clipboard.writeText`` 与 ``document.execCommand('copy')``
经常静默失败（没有权限、没有用户手势、或被 webview 裁掉），
表现为"点了复制、剪贴板没变"。这里改成由本地后端直接写系统剪贴板。

对外只有一个函数 :func:`set_text`，返回是否真的写成功。
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import sys
import time

__all__ = ["set_text"]

logger = logging.getLogger(__name__)

_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002


def set_text(text: str) -> bool:
    """把 ``text`` 放进系统剪贴板；成功返回 True。"""
    if sys.platform == "win32":
        return _set_text_win32(text)
    if sys.platform == "darwin":
        return _pipe(["pbcopy"], text)
    for cmd in (
        ["wl-copy"],
        ["xclip", "-selection", "clipboard"],
        ["xsel", "--clipboard", "--input"],
    ):
        if shutil.which(cmd[0]) and _pipe(cmd, text):
            return True
    logger.warning("没有可用的剪贴板工具（wl-copy / xclip / xsel）")
    return False


def _pipe(cmd: list[str], text: str) -> bool:
    try:
        proc = subprocess.run(
            cmd, input=text.encode("utf-8"), timeout=5, check=False
        )
    except (OSError, subprocess.SubprocessError) as exc:  # noqa: BLE001
        logger.warning("剪贴板命令失败（%s）：%s", cmd[0], exc)
        return False
    return proc.returncode == 0


def _set_text_win32(text: str) -> bool:
    import ctypes
    import ctypes.wintypes as wt

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    user32.OpenClipboard.argtypes = [wt.HWND]
    user32.OpenClipboard.restype = wt.BOOL
    user32.EmptyClipboard.restype = wt.BOOL
    user32.CloseClipboard.restype = wt.BOOL
    user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
    user32.SetClipboardData.restype = wt.HANDLE

    kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wt.HGLOBAL
    kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
    kernel32.GlobalUnlock.restype = wt.BOOL
    kernel32.GlobalFree.argtypes = [wt.HGLOBAL]
    kernel32.GlobalFree.restype = wt.HGLOBAL

    # Windows 剪贴板只认 CRLF
    normalized = text.replace("\r\n", "\n").replace("\n", "\r\n")
    payload = (normalized + "\0").encode("utf-16-le")

    # 剪贴板可能被别的程序短暂占用，最多等 ~0.3 秒
    for _ in range(10):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.03)
    else:
        logger.warning("打开剪贴板失败（可能被其它程序占用）")
        return False

    handle = None
    try:
        if not user32.EmptyClipboard():
            logger.warning("清空剪贴板失败")
            return False
        handle = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(payload))
        if not handle:
            logger.warning("剪贴板内存分配失败")
            return False
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            logger.warning("剪贴板内存锁定失败")
            return False
        try:
            ctypes.memmove(ptr, payload, len(payload))
        finally:
            kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(_CF_UNICODETEXT, handle):
            logger.warning("SetClipboardData 失败（err=%s）", ctypes.get_last_error())
            return False
        handle = None  # 所有权已交给系统，不能再 GlobalFree
        return True
    finally:
        if handle:
            kernel32.GlobalFree(handle)
        user32.CloseClipboard()


def get_text() -> str:
    """读回剪贴板文本（自检与测试用）。"""
    if sys.platform != "win32":
        return ""
    import ctypes
    import ctypes.wintypes as wt

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wt.HWND]
    user32.OpenClipboard.restype = wt.BOOL
    user32.GetClipboardData.argtypes = [wt.UINT]
    user32.GetClipboardData.restype = wt.HANDLE
    kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]

    for _ in range(10):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.03)
    else:
        return ""
    try:
        handle = user32.GetClipboardData(_CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()
