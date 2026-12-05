# -*- mode: python ; coding: utf-8 -*-
"""Nexus AI Tauri 后端 sidecar 打包配置（不含 PySide6）。

产物：``dist/sidecar/zf-backend.exe``（onefile）。
Tauri 把它作为 ``externalBin`` 带进安装包；安装后的应用不再依赖本机 Python。
"""
from __future__ import annotations

import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent
SRC = ROOT / "src"

init_text = (SRC / "nexus_ai" / "__init__.py").read_text(encoding="utf-8")
_match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', init_text, re.M)
APP_VERSION = _match.group(1) if _match else "0.0.0"

ICON = Path(SPECPATH) / "nexus.ico"

HTTP_STACK = ["httpx", "httpcore", "anyio", "sniffio", "certifi", "idna", "h11"]
VOICE_STACK = ["sounddevice", "vosk", "sherpa_onnx", "numpy"]


def _voice_binaries() -> list:
    import importlib.util

    from PyInstaller.utils.hooks import collect_dynamic_libs

    binaries: list = []
    try:
        binaries += collect_dynamic_libs("vosk")
    except Exception:  # noqa: BLE001
        pass
    try:
        spec = importlib.util.find_spec("sherpa_onnx")
        if spec and spec.origin:
            lib = Path(spec.origin).parent / "lib"
            if lib.is_dir():
                for item in lib.iterdir():
                    if item.suffix.lower() in (".pyd", ".dll"):
                        binaries.append((str(item), "sherpa_onnx/lib"))
    except Exception:  # noqa: BLE001
        pass
    try:
        spec = importlib.util.find_spec("_sounddevice_data")
        roots = list(spec.submodule_search_locations) if spec else []
        if roots:
            portaudio = Path(roots[0]) / "portaudio-binaries"
            if portaudio.is_dir():
                for dll in portaudio.glob("*.dll"):
                    binaries.append((str(dll), "_sounddevice_data/portaudio-binaries"))
    except Exception:  # noqa: BLE001
        pass
    return binaries


a = Analysis(
    [str(Path(SPECPATH) / "sidecar_entry.py")],
    pathex=[str(ROOT), str(SRC)],
    binaries=_voice_binaries(),
    datas=[
        (str(SRC / "nexus_ai" / "db" / "*.sql"), "nexus_ai/db"),
        # 新界面 + 网页聊天 + 表情包：sidecar 需要自己托管 /app
        (str(SRC / "nexus_ai" / "assets"), "nexus_ai/assets"),
    ],
    hiddenimports=sorted(
        set(collect_submodules("nexus_ai.services"))
        | set(collect_submodules("nexus_ai.runtime"))
        | set(collect_submodules("nexus_ai.db"))
        | set(collect_submodules("nexus_ai.core"))
        | set(collect_submodules("sherpa_onnx"))
        | set(HTTP_STACK)
        | set(VOICE_STACK)
    ),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # sidecar 不跑经典界面；PySide6 整个排除，安装包能小一大截
        "PySide6",
        "pytest",
        "pytestqt",
        "pytest_asyncio",
        "setuptools",
        "tkinter",
        "torch",
        "faster_whisper",
        "ctranslate2",
        "onnxruntime",
        "av",
        "tokenizers",
        "huggingface_hub",
        "hf_xet",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=None)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="zf-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(ICON) if ICON.is_file() else None,
    version=None,
)
