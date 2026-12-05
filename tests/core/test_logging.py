"""``nexus_ai.core.logging`` 测试：落盘、幂等、降级、异常钩子。"""
from __future__ import annotations

import logging
import sys

import pytest

from nexus_ai.core.config import AppPaths, get_app_paths
from nexus_ai.core.logging import (
    _HANDLER_MARK,
    get_logger,
    install_excepthook,
    is_configured,
    setup_logging,
    shutdown_logging,
)


def _marked_handlers() -> list[logging.Handler]:
    return [h for h in logging.getLogger().handlers if getattr(h, _HANDLER_MARK, False)]


def _read(path) -> str:
    for handler in _marked_handlers():  # 保证刷盘
        handler.flush()
    return path.read_text(encoding="utf-8")


@pytest.fixture
def log_file():
    """配置好日志并返回日志文件路径。"""
    setup_logging("DEBUG", force=True)
    yield get_app_paths().log_file
    shutdown_logging()


def test_creates_file_and_writes(log_file):
    get_logger("nexus_ai.test").info("你好，Nexus")
    content = _read(log_file)
    assert "你好，Nexus" in content
    assert "INFO" in content


def test_file_contains_thread_name_for_cross_thread_debug(log_file):
    get_logger("nexus_ai.test").warning("跨线程回调")
    assert "[MainThread]" in _read(log_file)


def test_setup_is_idempotent(log_file):
    first_count = len(_marked_handlers())
    again = setup_logging("INFO")
    assert again == log_file
    assert len(_marked_handlers()) == first_count, "重复调用不应叠加 handler"


def test_console_only_returns_none(tmp_path):
    setup_logging("INFO", file=False, force=True)
    assert _marked_handlers(), "至少应有控制台 handler"
    assert len([h for h in _marked_handlers() if isinstance(h, logging.FileHandler)]) == 0


def test_level_filtering(log_file):
    setup_logging("WARNING", force=True)
    log = get_logger("nexus_ai.test")
    log.info("这条不应出现")
    log.error("这条应出现")
    content = _read(log_file)
    assert "这条不应出现" not in content
    assert "这条应出现" in content


def test_unwritable_dir_degrades_without_raising(tmp_path):
    blocker = tmp_path / "blocked"
    blocker.write_text("我不是目录", encoding="utf-8")
    paths = AppPaths(
        data_dir=blocker,
        logs_dir=blocker / "logs",
        cache_dir=blocker / "cache",
        db_path=blocker / "nexus.db",
        settings_path=blocker / "settings.json",
        log_file=blocker / "logs" / "nexus.log",
    )
    result = setup_logging("INFO", paths=paths, force=True)
    assert result is None, "不可写时必须降级为纯控制台，而不是抛异常"
    assert _marked_handlers(), "仍应有控制台输出"


def test_get_logger_returns_stdlib_logger():
    assert get_logger("nexus_ai.x") is logging.getLogger("nexus_ai.x")


def test_shutdown_removes_handlers(log_file):
    assert is_configured()
    shutdown_logging()
    assert not is_configured()
    assert _marked_handlers() == []


def test_excepthook_logs_uncaught_exception(log_file):
    install_excepthook()
    original = sys.excepthook
    try:
        try:
            raise ValueError("模拟未捕获异常")
        except ValueError:
            sys.excepthook(*sys.exc_info())
    finally:
        sys.excepthook = original
    content = _read(log_file)
    assert "未捕获异常" in content
    assert "模拟未捕获异常" in content
