"""Windows 上"不弹控制台窗口"地启动子进程。

为什么需要
----------
GUI 程序（``pythonw.exe`` / PyInstaller ``--windowed``）**本身没有控制台**，
此时子进程（PowerShell / CMD）默认会**新开一个控制台窗口**——于是用户在
聊天时看到黑色窗口一闪而过，甚至一直挂着。

Windows 提供了两个正交的手段，两边一起用最稳：

* ``CREATE_NO_WINDOW``：子进程**不创建**控制台窗口（连新的都没有）；
* ``STARTUPINFO`` + ``SW_HIDE``：万一还是要创建，就把它藏起来。

非 Windows 平台没有这套机制，返回空字典即可。
"""
from __future__ import annotations

import os
import subprocess
from typing import Any

__all__ = [
    "hidden_subprocess_kwargs",
    "run_hidden",
    "spawn_hidden",
    "enable_dark_title_bar",
]


def hidden_subprocess_kwargs() -> dict[str, Any]:
    """返回"隐藏控制台窗口"的 ``subprocess`` 关键字参数。

    非 Windows 平台返回 ``{}``（参数原样透传给 ``subprocess.run`` 也没问题，
    但这里保持干净些——``startupinfo`` 只在 Windows 有意义）。
    """
    if os.name != "nt":
        return {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = subprocess.SW_HIDE
    return {
        "creationflags": subprocess.CREATE_NO_WINDOW,
        "startupinfo": startupinfo,
    }


def run_hidden(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
    """``subprocess.run`` 的"无控制台窗口"版本。"""
    kwargs.update(hidden_subprocess_kwargs())
    return subprocess.run(args, **kwargs)  # noqa: S603 - 调用方传入固定参数


def spawn_hidden(command: str, **kwargs: Any) -> subprocess.Popen:
    """在后台启动一条命令，**不弹控制台窗口**。

    用于"按需拉起本地服务"（例如用户自己的 TTS 服务）：命令是一整行，
    按 Windows 的命令行语义拆分；进程与当前程序同生命周期，父进程退出时
    由系统回收。

    Args:
        command: 整行命令，例如
            ``C:\\AI\\TTS\\environment\\Scripts\\python.exe C:\\AI\\TTS\\server.py``
        kwargs: 透传给 :class:`subprocess.Popen`（``cwd`` / ``env`` 等）。

    Returns:
        已启动的进程对象。

    Note:
        Windows **不会**因为父进程退出就杀掉子进程，所以调用方若希望
        服务随程序一起结束，需要自己 ``terminate()``。

    Raises:
        ValueError: 命令为空。
        OSError: 命令无法启动（可执行文件不存在等）。
    """
    text = (command or "").strip()
    if not text:
        raise ValueError("启动命令为空")
    # 去掉可能存在的引号（Windows 上带空格的路径常被写成 "C:\Program Files\..."）
    args = [token.strip('"') for token in text.split() if token.strip('"')]
    kwargs.setdefault("stdin", subprocess.DEVNULL)
    kwargs.setdefault("stdout", subprocess.DEVNULL)
    kwargs.setdefault("stderr", subprocess.DEVNULL)
    kwargs.update(hidden_subprocess_kwargs())
    return subprocess.Popen(args, **kwargs)  # noqa: S603 - 命令由用户在设置里指定


#: DWM 属性：沉浸式暗色模式（Win10 20H1+ / Win11 用 20，更早的用 19）
_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1 = 19


def enable_dark_title_bar(window: Any) -> bool:
    """把 Windows **原生标题栏**切成深色。

    不用"无边框窗口 + 自绘标题栏"——那会破坏系统的窗口管理（拖动、
    双击最大化、贴边分屏、Aero 毛玻璃），Windows 11 的窗口阴影也会变形。
    这里走 DWM 的沉浸式暗色模式：标题栏仍是系统画的，只是换成深色。

    Args:
        window: 任意 QWidget（会取它的原生窗口句柄）。

    Returns:
        是否成功（系统不支持时返回 False，不抛异常）。
    """
    if os.name != "nt":
        return False
    try:
        import ctypes

        hwnd = int(window.winId())
        value = ctypes.c_int(1)
        dwmapi = ctypes.windll.dwmapi
        for attribute in (
            _DWMWA_USE_IMMERSIVE_DARK_MODE,
            _DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1,
        ):
            result = dwmapi.DwmSetWindowAttribute(
                hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
            )
            if result == 0:
                return True
    except Exception:  # noqa: BLE001 - 非 Windows / 老系统直接放弃
        return False
    return False
