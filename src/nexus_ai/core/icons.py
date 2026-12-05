"""应用图标加载。

图标资源统一放在 ``nexus_ai/assets/`` 下（打包时作为数据文件一起带上），
这样开发模式与打包产物的图标**完全一致**——否则窗口左上角会退回
Python/Qt 的默认图标。
"""
from __future__ import annotations

from pathlib import Path

__all__ = ["icon_path", "app_icon"]

#: 图标文件名（多尺寸 ICO：256/128/64/48/32/16）
ICON_FILENAME = "nexus.ico"


def _assets_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "assets"


def icon_path() -> Path | None:
    """返回图标文件路径；找不到返回 ``None``。"""
    candidate = _assets_dir() / ICON_FILENAME
    if candidate.is_file():
        return candidate
    # 开发模式兜底：仓库里的 packaging/nexus.ico
    repo_packaging = _assets_dir().parents[2] / "packaging" / ICON_FILENAME
    if repo_packaging.is_file():
        return repo_packaging
    return None


def app_icon():
    """返回 ``QIcon``（找不到资源时返回空图标，不抛异常）。

    ``QIcon`` 依赖 Qt，因此这里**延迟导入**——``core`` 包要能脱离 Qt 使用。
    """
    from PySide6.QtGui import QIcon

    path = icon_path()
    return QIcon(str(path)) if path is not None else QIcon()
