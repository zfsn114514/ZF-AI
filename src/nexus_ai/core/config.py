"""应用数据目录与关键文件路径解析。

约定
----
Windows 上所有可写数据放在 ``%APPDATA%/NexusAI/``::

    %APPDATA%/NexusAI/
    ├── nexus.db          # SQLite 业务库（Agent 02 使用）
    ├── settings.json     # 键值设置（Agent 07 使用，若不用 SQLite 表）
    ├── logs/             # 滚动日志（本包 logging 模块写入）
    │   └── nexus.log
    └── cache/            # 临时缓存（模型清单、头像等）

测试与便携模式
--------------
设置环境变量 ``NEXUS_AI_HOME`` 可整体重定向数据目录（程序行为不变）::

    set NEXUS_AI_HOME=D:\\NexusAIData

这是**唯一的**路径注入手段——各 Agent 不要自己拼 ``%APPDATA%``，
一律调用 :func:`get_app_paths`，否则测试无法隔离。
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "APP_NAME",
    "APP_DIR_NAME",
    "ENV_HOME",
    "DEFAULT_DB_FILENAME",
    "DEFAULT_SETTINGS_FILENAME",
    "LOG_DIR_NAME",
    "CACHE_DIR_NAME",
    "AppPaths",
    "resolve_data_dir",
    "default_data_dir",
    "get_app_paths",
    "ensure_dirs",
]

#: 展示名（窗口标题 / 关于 / 日志语义）
APP_NAME = "ZF AI"
#: 磁盘目录名（%APPDATA% 下的文件夹）
#: **有意保持 NexusAI 不变**：改名只影响展示，若换目录会让用户已积累的
#: 角色、聊天记录、记忆凭空消失。数据目录属于"存储协议"，不随品牌改。
APP_DIR_NAME = "NexusAI"
#: 覆盖数据根目录的环境变量
ENV_HOME = "NEXUS_AI_HOME"

DEFAULT_DB_FILENAME = "nexus.db"
DEFAULT_SETTINGS_FILENAME = "settings.json"
LOG_DIR_NAME = "logs"
LOG_FILENAME = "nexus.log"
CACHE_DIR_NAME = "cache"


@dataclass(frozen=True, slots=True)
class AppPaths:
    """应用所有可写路径的集合（全部为绝对路径，未创建）。"""

    data_dir: Path
    logs_dir: Path
    cache_dir: Path
    db_path: Path
    settings_path: Path
    log_file: Path

    def as_dict(self) -> dict[str, str]:
        """便于日志与 ``/debug`` 页面展示。"""
        return {
            "data_dir": str(self.data_dir),
            "logs_dir": str(self.logs_dir),
            "cache_dir": str(self.cache_dir),
            "db_path": str(self.db_path),
            "settings_path": str(self.settings_path),
            "log_file": str(self.log_file),
        }


def _default_roaming_dir() -> Path:
    """平台默认的用户可写根目录（不含应用子目录）。"""
    if os.name == "nt":  # Windows：优先 %APPDATA%
        roaming = os.environ.get("APPDATA")
        if roaming:
            return Path(roaming)
        return Path.home() / "AppData" / "Roaming"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg)
    return Path.home() / ".local" / "share"


def default_data_dir() -> Path:
    """平台默认的数据目录（**忽略** ``NEXUS_AI_HOME``）。

    用于"共享资产"（比如几十 MB 的语音识别模型）——这类东西不该跟着
    每个隔离出来的临时数据目录走，否则每换一个数据目录就要重新下载一次。
    """
    return (_default_roaming_dir() / APP_DIR_NAME).resolve()


def resolve_data_dir(data_dir: str | os.PathLike[str] | None = None) -> Path:
    """解析应用数据根目录（不创建）。

    Args:
        data_dir: 显式覆盖（测试用）；为 ``None`` 时依次回退到
            环境变量 ``NEXUS_AI_HOME``、平台默认目录 + ``NexusAI``。

    Returns:
        绝对路径 ``.../NexusAI``。
    """
    if data_dir is not None:
        return Path(data_dir).expanduser().resolve()
    env_home = os.environ.get(ENV_HOME)
    if env_home:
        return Path(env_home).expanduser().resolve()
    return default_data_dir()


def get_app_paths(data_dir: str | os.PathLike[str] | None = None) -> AppPaths:
    """返回 :class:`AppPaths`（只计算路径，**不创建目录**）。"""
    root = resolve_data_dir(data_dir)
    logs_dir = root / LOG_DIR_NAME
    return AppPaths(
        data_dir=root,
        logs_dir=logs_dir,
        cache_dir=root / CACHE_DIR_NAME,
        db_path=root / DEFAULT_DB_FILENAME,
        settings_path=root / DEFAULT_SETTINGS_FILENAME,
        log_file=logs_dir / LOG_FILENAME,
    )


def ensure_dirs(paths: AppPaths | None = None) -> AppPaths:
    """确保数据子目录存在（幂等），返回同一 :class:`AppPaths`。

    只创建 ``data_dir`` / ``logs_dir`` / ``cache_dir``；
    ``nexus.db`` 由 Agent 02 的 Database 初始化负责创建。
    """
    paths = paths or get_app_paths()
    for directory in (paths.data_dir, paths.logs_dir, paths.cache_dir):
        directory.mkdir(parents=True, exist_ok=True)
    return paths
