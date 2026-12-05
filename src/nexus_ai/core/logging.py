"""统一日志配置（控制台 + 滚动文件）。

用法
----
在应用启动入口**调用一次**::

    from nexus_ai.core.logging import setup_logging, get_logger
    setup_logging()                      # 控制台 INFO + 文件 DEBUG
    log = get_logger(__name__)
    log.info("启动完成")

各 Agent 的业务模块**只调用** :func:`get_logger`，不要自己 ``addHandler`` /
``basicConfig``——否则会出现重复日志行、文件句柄泄漏（Windows 上会锁定日志文件）。

落盘位置
--------
``%APPDATA%/NexusAI/logs/nexus.log``，单文件 5 MB × 5 份滚动，UTF-8 编码。
可用 ``NEXUS_AI_HOME`` 重定向（见 :mod:`nexus_ai.core.config`）。

线程安全
--------
标准库 ``logging`` 内部已加锁；本模块的 :func:`setup_logging` 幂等且只应在启动时
由单线程调用一次。
"""
from __future__ import annotations

import logging
import logging.handlers
import sys
import threading
from pathlib import Path

from nexus_ai.core.config import AppPaths, ensure_dirs, get_app_paths

__all__ = [
    "CONSOLE_FORMAT",
    "FILE_FORMAT",
    "MAX_BYTES",
    "BACKUP_COUNT",
    "setup_logging",
    "get_logger",
    "install_excepthook",
    "is_configured",
    "shutdown_logging",
]

#: 控制台格式：短、对齐、便于肉眼扫
CONSOLE_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)-26s | %(message)s"
#: 文件格式：带线程名与行号，便于排查跨线程回调问题
FILE_FORMAT = (
    "%(asctime)s | %(levelname)-7s | %(name)s:%(lineno)d | "
    "[%(threadName)s] | %(message)s"
)
DATE_FORMAT = "%H:%M:%S"

MAX_BYTES = 5 * 1024 * 1024
BACKUP_COUNT = 5

#: 标记本模块安装的 handler，便于幂等判断与清理
_HANDLER_MARK = "_nexus_ai_handler"

_lock = threading.RLock()
_state: dict[str, object] = {"configured": False, "log_file": None}


def _coerce_level(level: int | str) -> int:
    if isinstance(level, int):
        return level
    resolved = logging.getLevelName(str(level).upper())
    return resolved if isinstance(resolved, int) else logging.INFO


def _make_console_handler(level: int, fmt: str) -> logging.Handler:
    stream = sys.stderr
    # Windows 控制台可能是 GBK：中文日志不应因为编码问题让进程报错退出
    reconfigure = getattr(stream, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(errors="backslashreplace")
        except (ValueError, OSError):  # 已被替换/关闭的流
            pass
    handler = logging.StreamHandler(stream)
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter(fmt, DATE_FORMAT))
    setattr(handler, _HANDLER_MARK, True)
    return handler


def _make_file_handler(log_file: Path, level: int, fmt: str) -> logging.Handler | None:
    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            log_file,
            maxBytes=MAX_BYTES,
            backupCount=BACKUP_COUNT,
            encoding="utf-8",
            delay=True,  # 首条日志才真正打开文件，避免空转占句柄
        )
    except OSError:  # 目录不可写（只读介质 / 权限不足）：降级为纯控制台
        return None
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter(fmt, DATE_FORMAT))
    setattr(handler, _HANDLER_MARK, True)
    return handler


def is_configured() -> bool:
    """是否已经由 :func:`setup_logging` 配置过。"""
    return bool(_state["configured"])


def setup_logging(
    level: int | str = logging.INFO,
    *,
    console: bool = True,
    file: bool = True,
    force: bool = False,
    paths: AppPaths | None = None,
    console_level: int | str | None = None,
) -> Path | None:
    """配置根 logger（幂等）。

    Args:
        level: 文件日志级别（默认 ``INFO``）；同时作为根 logger 级别下限。
        console: 是否输出到控制台（stderr）。打包为窗口程序时建议 ``True``，
            重定向到 ``nul`` 也无副作用。
        file: 是否写滚动文件。
        force: 强制重新配置（先移除本模块安装的 handler）。仅测试使用。
        paths: 数据路径；``None`` 时用 :func:`get_app_paths` 解析。
        console_level: 控制台级别，``None`` 时与 ``level`` 相同。

    Returns:
        实际生效的日志文件路径；未启用文件日志或不可写时返回 ``None``。
    """
    global _state
    file_level = _coerce_level(level)
    console_level_int = (
        file_level if console_level is None else _coerce_level(console_level)
    )

    with _lock:
        root = logging.getLogger()
        if _state["configured"] and not force:
            root.setLevel(min(file_level, console_level_int))
            return _state["log_file"]  # type: ignore[return-value]

        if force:
            for handler in list(root.handlers):
                if getattr(handler, _HANDLER_MARK, False):
                    root.removeHandler(handler)
                    try:
                        handler.close()
                    except Exception:  # noqa: BLE001 - 关闭失败不应影响启动
                        pass

        root.setLevel(min(file_level, console_level_int))

        if console:
            root.addHandler(_make_console_handler(console_level_int, CONSOLE_FORMAT))

        log_file: Path | None = None
        if file:
            resolved = paths or get_app_paths()
            try:
                ensure_dirs(resolved)
            except OSError:
                pass
            handler = _make_file_handler(resolved.log_file, file_level, FILE_FORMAT)
            if handler is not None:
                root.addHandler(handler)
                log_file = resolved.log_file

        _state = {"configured": True, "log_file": log_file}
        if log_file is None:
            root.warning(
                "文件日志已禁用或不可写，仅输出到控制台（数据目录可能无写权限）"
            )
        else:
            logging.getLogger(__name__).debug("日志已就绪：%s", log_file)
        return log_file


def shutdown_logging() -> None:
    """刷盘并移除本模块安装的 handler（退出前调用，避免 Windows 文件占用）。"""
    global _state
    with _lock:
        root = logging.getLogger()
        for handler in list(root.handlers):
            if getattr(handler, _HANDLER_MARK, False):
                try:
                    handler.flush()
                    handler.close()
                except Exception:  # noqa: BLE001
                    pass
                root.removeHandler(handler)
        _state = {"configured": False, "log_file": None}


def get_logger(name: str) -> logging.Logger:
    """获取模块 logger（等价于 ``logging.getLogger``，统一入口便于日后替换）。

    业务模块用法::

        from nexus_ai.core.logging import get_logger
        log = get_logger(__name__)
    """
    return logging.getLogger(name)


def install_excepthook() -> None:
    """把未捕获异常（主线程 + 子线程）记入日志，避免双击启动时静默闪退。

    桌面程序没有终端可看 traceback，不装钩子的话用户只能看到窗口消失。
    """
    log = get_logger("nexus_ai.excepthook")
    previous_hook = sys.excepthook

    def _hook(exc_type, exc_value, exc_tb):  # type: ignore[no-untyped-def]
        if issubclass(exc_type, KeyboardInterrupt):
            previous_hook(exc_type, exc_value, exc_tb)
            return
        log.critical("未捕获异常，应用即将退出", exc_info=(exc_type, exc_value, exc_tb))

    sys.excepthook = _hook

    original_thread_hook = threading.excepthook

    def _thread_hook(args):  # type: ignore[no-untyped-def]
        if args.exc_type is SystemExit:
            return
        log.error(
            "线程 %s 未捕获异常",
            getattr(args.thread, "name", "?"),
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    threading.excepthook = _thread_hook
    _state["original_thread_hook"] = original_thread_hook
