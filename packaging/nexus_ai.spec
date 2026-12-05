# -*- mode: python ; coding: utf-8 -*-
"""Nexus AI Windows x64 打包配置（Agent 10）。

* onedir 布局，产物 ``dist/NexusAI-<版本>/NexusAI.exe``。
* 版本单源：从 ``src/nexus_ai/__init__.py`` 读取 ``__version__``。
* 仅打包运行时必需内容；**排除** tests / docs / packaging / .venv；
  **绝不打包任何本地模型权重**。
* PySide6 由 PyInstaller 官方 hook 自动收集 widgets 依赖；
  显式排除 WebEngine / Pdf / Multimedia 等本应用未用的大型模块。

**必须显式收集整个 ``nexus_ai`` 包**（关键）
--------------------------------------------
业务服务是用 ``importlib.import_module("nexus_ai.services.xxx")``
**动态**装载的（见 ``runtime/registry.py``），PyInstaller 的静态分析看不到
这些 import —— 早先的打包因此漏掉了 services / db / httpx，
产物启动后**全部槽位静默降级成 Mock**：
状态栏永远显示假的 ``demo-chat-8b``，用户自己的模型怎么都接不上。
所以这里用 ``collect_submodules("nexus_ai")`` 把整包收进来，
并显式带上 httpx 及其依赖（缺 httpx → 聊天与 Provider 服务直接退回 Mock）。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent  # packaging/ 的上一级，即仓库根
SRC = ROOT / "src"

# ---- 版本单源 -------------------------------------------------------------
init_text = (SRC / "nexus_ai" / "__init__.py").read_text(encoding="utf-8")
_match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', init_text, re.M)
if not _match:
    raise SystemExit("无法从 src/nexus_ai/__init__.py 解析 __version__")
APP_VERSION = _match.group(1)

ICON = Path(SPECPATH) / "nexus.ico"

block_cipher = None

#: httpx 及其运行期依赖——缺任何一个，聊天/Provider 槽位就会退回 Mock
HTTP_STACK = [
    "httpx",
    "httpcore",
    "anyio",
    "sniffio",
    "certifi",
    "idna",
    "h11",
    "qasync",
]

#: 语音栈：麦克风采集（sounddevice）与离线识别（vosk）。
#: 两者都是**懒加载**的，缺了只是"语音不可用"，不影响其余功能；
#: 装了就应该真的能用，所以必须显式打进包（vosk 的模型在 %APPDATA%，不在包内）。
VOICE_STACK = [
    "sounddevice",
    "vosk",
]


def _voice_binaries() -> list:
    """语音栈的原生库。

    PyInstaller 没有 sounddevice / vosk 的 hook，缺了这些 DLL 的话
    导入就失败（麦克风与离线识别都不可用）。

    * ``vosk``：``libvosk.dll`` 等，放在包目录里（vosk 按自身目录加载）；
    * ``sounddevice``：``_sounddevice_data/portaudio-binaries/*.dll``。
    """
    import importlib.util

    from PyInstaller.utils.hooks import collect_dynamic_libs

    binaries: list = []
    try:
        binaries += collect_dynamic_libs("vosk")
    except Exception:  # noqa: BLE001 - 没装 vosk 就跳过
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
    [str(Path(SPECPATH) / "entry_point.py")],
    pathex=[str(ROOT), str(SRC)],
    binaries=_voice_binaries(),
    # 数据库 schema 是运行时读的文件（migrations.py 用 __file__ 同目录找它们），
    # 纯 Python 模块进 PYZ 后 __file__ 指向虚拟路径，必须把 .sql 作为真实文件
    # 放到 <_MEIPASS>/nexus_ai/db/ 下，否则建库失败（"数据库不可用"）。
    datas=[
        (str(SRC / "nexus_ai" / "db" / "*.sql"), "nexus_ai/db"),
        # 应用图标：开发模式与产物必须一致，否则窗口左上角是默认 Python 图标
        (str(SRC / "nexus_ai" / "assets" / "*"), "nexus_ai/assets"),
        # 表情包资源（含 tags.json 与 19 个分类目录）
        (str(SRC / "nexus_ai" / "assets" / "memes"), "nexus_ai/assets/memes"),
        # 网页聊天前端（index.html / app.css / app.js）
        (str(SRC / "nexus_ai" / "assets" / "webchat"), "nexus_ai/assets/webchat"),
    ],
    hiddenimports=sorted(
        set(collect_submodules("nexus_ai")) | set(HTTP_STACK) | set(VOICE_STACK)
    ),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # 测试与文档不打进产物
        "pytest",
        "pytestqt",
        "pytest_asyncio",
        "setuptools",
        "tkinter",
        # 未使用的 PySide6 大模块
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebChannel",
        "PySide6.QtPdf",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.QtNetworkAuth",
        "PySide6.QtSql",
        "PySide6.QtTest",
        # 语音栈的"重装备选"：默认走 Vosk（libvosk.dll 25MB，已在上面打进包）。
        # faster-whisper 那条路会连带 torch / ctranslate2 / onnxruntime / av /
        # tokenizers / huggingface_hub 近 800MB——产物里带上不划算，
        # 缺了就退到 Vosk，语音输入与自动朗读都不受影响。
        "torch",
        "faster_whisper",
        "ctranslate2",
        "onnxruntime",
        "av",
        "tokenizers",
        "huggingface_hub",
        "hf_xet",
        # 注意：numpy 不能排除！sounddevice 顶层就 import numpy，
        # 排除了它——打包产物里的麦克风直接导不进来（“语音不可用”）。
    ],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ZFAI",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,          # GUI 程序，无控制台
    icon=str(ICON) if ICON.is_file() else None,
    version=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name=f"ZF-AI-{APP_VERSION}",
)
