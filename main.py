"""Nexus AI 启动入口。

``main.py`` **只做启动编排**，不含任何业务逻辑与界面布局：

    解析参数 → 准备运行环境（目录/日志/异常钩子）→ 建 QApplication 与应用样式
    → 装配 Services（缺位 Mock 兜底）→ 创建主窗口 → 跑 qasync 事件循环
    → 退出时释放服务资源

用法::

    python main.py                      # 正常启动（真实服务优先，缺失自动 Mock）
    python main.py --mock               # 强制全 Mock（UI 开发预览 / 故障隔离）
    python main.py --log-level DEBUG    # 打开调试日志（文件日志同样生效）
    python main.py --smoke-exit 3       # 启动 3 秒后自动退出（CI / 打包冒烟）
    python main.py --data-dir D:/tmp/x  # 指定数据目录（等价 NEXUS_AI_HOME）

日志位置：``%APPDATA%/NexusAI/logs/nexus.log``
"""
from __future__ import annotations

import argparse
import asyncio
import signal
import sys
import threading
import time
from pathlib import Path

# --------------------------------------------------------------------------
# src 布局兼容：未执行 pip install -e . 时也能 `python main.py`
# --------------------------------------------------------------------------
_ROOT = Path(__file__).resolve().parent
_SRC = _ROOT / "src"
for _path in (str(_ROOT), str(_SRC)):
    if _path not in sys.path and Path(_path).is_dir():
        sys.path.insert(0, _path)
try:
    import nexus_ai  # noqa: F401
except ModuleNotFoundError:  # pragma: no cover - 仅在异常布局下触发
    pass

from nexus_ai import __version__  # noqa: E402
from nexus_ai.core.logging import get_logger, shutdown_logging  # noqa: E402

from bootstrap import (  # noqa: E402
    build_services,
    describe_services,
    prepare_runtime,
    shutdown_services,
    wait_for_auto_provider,
)

log = get_logger("nexus_ai.main")


def parse_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    """解析自有参数，其余（如 ``-style``）原样透传给 Qt。"""
    parser = argparse.ArgumentParser(
        prog="nexus-ai",
        description="Nexus AI —— Windows 桌面 AI 角色交互软件",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="强制使用内存 Mock 服务（不接数据库/不连模型）",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="日志级别（默认 INFO）",
    )
    parser.add_argument(
        "--data-dir",
        default=None,
        metavar="PATH",
        help="覆盖数据目录（默认 %%APPDATA%%/NexusAI）",
    )
    parser.add_argument(
        "--smoke-exit",
        type=float,
        default=None,
        metavar="SECONDS",
        help="启动后 N 秒自动退出，用于 CI 与打包冒烟验证",
    )
    parser.add_argument(
        "--check-tts",
        nargs="?",
        const="你好，这是语音自检。",
        default=None,
        metavar="TEXT",
        help="朗读一段文本后退出（验证朗读引擎 / 语音模型是否接好，不开窗口）",
    )
    parser.add_argument(
        "--ask",
        default=None,
        metavar="TEXT",
        help="发一条消息并打印回复后退出（验证联网搜索 / 深度思考，不开窗口）",
    )
    parser.add_argument(
        "--serve-web",
        action="store_true",
        help="只启动本地服务与新界面（不开窗口），供 Tauri 等外壳调用",
    )
    parser.add_argument(
        "--ui-web",
        action="store_true",
        help="用内嵌浏览器窗口打开新界面（无需 Rust / Tauri；现在也是默认界面）",
    )
    parser.add_argument(
        "--ui-classic",
        action="store_true",
        help="改回经典 PySide6 界面（新界面无法加载时的备用入口）",
    )
    parser.add_argument(
        "--web-port",
        type=int,
        default=8777,
        metavar="PORT",
        help="新界面服务的端口（默认 8777）",
    )
    parser.add_argument(
        "--list-models",
        default=None,
        metavar="URL",
        help="列出该接口地址下的可用模型后退出（如 http://127.0.0.1:11434/v1）",
    )
    parser.add_argument(
        "--api-key",
        default="",
        metavar="KEY",
        help="配合 --list-models 使用（本地服务通常留空）",
    )
    parser.add_argument(
        "--version", action="version", version=f"Nexus AI {__version__}"
    )
    args, qt_args = parser.parse_known_args(argv)
    return args, qt_args


def _run_ask(services, text: str, timeout: float = 240.0) -> int:
    """``--ask``：走真实聊天链路发一条消息，把回复 / 思考过程 / 开关状态打出来。

    用途：在**打包产物**上验证"联网搜索 + 深度思考"是否真的生效——
    窗口里不好自动化，命令行走的是同一条 ChatService 路径。
    """
    import threading  # noqa: PLC0415

    from nexus_ai.core.models import Character  # noqa: PLC0415

    # 后台自动接入本地模型服务可能还没跑完——先等它，否则会误报
    # "尚未配置模型服务"。
    wait_for_auto_provider(timeout=25.0)

    chat = getattr(services, "chat", None)
    chars = getattr(services, "characters", None)
    if chat is None or chars is None:
        log.error("对话自检：聊天或角色服务未装配")
        return 2

    existing = chars.list_characters()
    if existing:
        character = existing[0]
    else:
        character = chars.save_character(
            Character(
                id="",
                name="CLI",
                persona="你是一个简洁诚实的助手。",
                greeting="",
                tags=[],
                avatar_color="#4a90d9",
            )
        )

    resolved = None
    resolver = getattr(chat, "_defaults_resolver", None)
    if callable(resolver):
        try:
            resolved = resolver(character.id)
        except Exception:  # noqa: BLE001 - 只是打印用
            resolved = None
    log.info(
        "对话自检：模型=%s｜联网搜索=%s｜深度思考=%s",
        getattr(resolved, "model_id", "?"),
        getattr(resolved, "web_search", "?"),
        getattr(resolved, "deep_thinking", "?"),
    )

    done = threading.Event()
    chunks: list[str] = []
    thinking: list[str] = []
    errors: list[str] = []

    def _finish(_message) -> None:
        done.set()

    def _fail(message: str) -> None:
        errors.append(str(message))
        done.set()

    started = time.monotonic()
    chat.send_message(
        character.id,
        [],
        text,
        on_chunk=chunks.append,
        on_thinking=thinking.append,
        on_finished=_finish,
        on_error=_fail,
    )
    if not done.wait(timeout):
        log.error("对话自检：超过 %.0f 秒未完成", timeout)
        return 1
    elapsed = time.monotonic() - started
    if errors:
        log.error("对话自检失败：%s", errors[-1])
        return 1
    content = "".join(chunks).strip()
    log.info(
        "对话自检成功：用时 %.1f 秒，正文 %d 字，思考过程 %d 字",
        elapsed,
        len(content),
        len("".join(thinking)),
    )
    log.info("回复：%s", content[:500])
    return 0


def _run_list_models(services, base_url: str, api_key: str) -> int:
    """``--list-models``：不开窗口，直接问服务端有哪些模型。

    和界面上的「扫描模型」走同一条服务层方法，方便用户/客服在命令行确认
    "地址对不对、服务起没起、模型加载没有"。
    """
    from nexus_ai.ui.viewmodels.interfaces import ProviderConfig  # noqa: PLC0415

    providers = getattr(services, "providers", None)
    fetch = getattr(providers, "fetch_models", None)
    if not callable(fetch):
        log.error("模型列表：未装配 Provider 服务")
        return 2
    config = ProviderConfig(
        id="",
        name="CLI",
        provider_type="openai_compatible",
        base_url=base_url,
        api_key=api_key,
        model_id="",
        enabled=False,
    )
    try:
        models = fetch(config, timeout=10.0)
    except Exception as exc:  # noqa: BLE001 - 自检要把原因写进日志
        log.error("模型列表拉取失败（%s）：%s", base_url, exc)
        return 1
    if not models:
        log.warning("模型列表为空（%s）：服务端可能还没加载模型", base_url)
        return 1
    log.info("模型列表（%s，共 %d 个）：%s", base_url, len(models), ", ".join(models))
    return 0


def _run_tts_check(services, text: str) -> int:
    """``--check-tts``：不打开界面，跑一遍真实的「文字 → 语音 → 播放」。

    为什么需要：语音出问题时，用户能看到的只有"没声音"。这个命令把引擎、
    失败原因、音频时长直接写进日志/终端，一条命令就能定位是配置、网络还是
    播放设备的问题。
    """
    voice = getattr(services, "voice", None)
    if voice is None:
        log.error("语音自检：未装配语音服务")
        return 2
    try:
        backend = str(getattr(voice, "tts_backend_name", "") or "?")
        ok, reason = voice.tts_available()
    except Exception as exc:  # noqa: BLE001 - 自检失败要打印原因而不是堆栈
        log.error("语音自检：探测失败 %s: %s", type(exc).__name__, exc)
        return 2
    log.info("语音自检：引擎=%s 可用=%s%s", backend, ok, f" 原因={reason}" if reason else "")
    if not ok:
        return 2

    done = threading.Event()
    errors: list[str] = []

    def _on_done() -> None:
        done.set()

    def _on_error(message: str) -> None:
        errors.append(str(message))
        done.set()

    started = time.monotonic()
    speak_id = voice.speak(
        text, on_done=_on_done, on_error=_on_error, rate=0, volume=100
    )
    if not speak_id:
        log.error("语音自检：朗读未能启动（%s）", errors[-1] if errors else "未知原因")
        return 1
    if not done.wait(timeout=180):
        log.error("语音自检：超过 180 秒仍未完成（模型可能卡住）")
        return 1
    elapsed = time.monotonic() - started
    if errors:
        log.error("语音自检失败：%s", errors[-1])
        return 1
    log.info("语音自检成功：引擎=%s 用时 %.2f 秒，文本=%r", backend, elapsed, text)
    return 0


def _run_serve_web(services, port: int) -> int:
    """``--serve-web``：只跑 HTTP 服务（Tauri 外壳 / 浏览器预览用）。

    不创建 QApplication，因此即使 PySide6 装坏了也能起来。
    """
    import time  # noqa: PLC0415

    from nexus_ai.services.webchat.server import WebChatServer  # noqa: PLC0415

    server = WebChatServer(services, port=port)
    if not server.start(force=True):
        log.error("新界面服务启动失败：%s", server.status().get("error"))
        return 1
    print(server.app_url(), flush=True)
    log.info("新界面服务已启动：%s", server.app_url())
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        log.info("收到中断信号，停止新界面服务")
    finally:
        server.stop()
    return 0


def _install_signal_handlers(app) -> None:
    """让 Ctrl+C 能退出 Qt 事件循环。"""

    def _quit(*_args) -> None:
        log.info("收到中断信号，正在退出…")
        app.quit()

    for name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            signal.signal(sig, _quit)
        except (ValueError, OSError):  # 非主线程 / 平台不支持
            pass


def _run_event_loop(app) -> int:
    """在 qasync 事件循环中运行应用（不可用时退回 Qt 原生循环）。"""
    try:
        import qasync
    except ImportError:  # pragma: no cover - 依赖缺失属异常部署
        log.warning("未安装 qasync，退回 Qt 原生事件循环（异步服务不可用）")
        return int(app.exec())

    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)
    try:
        log.debug("qasync 事件循环已启动")
        loop.run_forever()
    finally:
        try:
            loop.close()
        except Exception:  # noqa: BLE001 - 关闭失败不应影响退出码
            log.exception("关闭事件循环时出错")
        finally:
            asyncio.set_event_loop(None)
    return 0


def main(argv: list[str] | None = None) -> int:
    """应用主函数，返回进程退出码。"""
    try:  # PyInstaller 打包后多进程安全
        import multiprocessing

        multiprocessing.freeze_support()
    except Exception:  # noqa: BLE001
        pass

    argv = list(sys.argv[1:] if argv is None else argv)
    args, qt_args = parse_args(argv)

    paths = prepare_runtime(log_level=args.log_level, data_dir=args.data_dir)
    log.info("Nexus AI %s 启动中（数据目录：%s）", __version__, paths.data_dir)

    if args.serve_web:
        report: dict[str, str] = {}
        services = build_services(force_mock=args.mock, report=report)
        log.info("服务装配结果：%s", describe_services(services, report))
        try:
            return _run_serve_web(services, int(args.web_port))
        finally:
            shutdown_services(services)
            shutdown_logging()

    try:
        from PySide6.QtCore import QTimer
        from nexus_ai.ui.app import create_application, create_main_window
    except Exception:  # noqa: BLE001 - UI 依赖损坏时给出可读结论而非裸 traceback
        log.exception("无法加载界面层（PySide6 / nexus_ai.ui），启动终止")
        shutdown_logging()
        return 1

    app = create_application([sys.argv[0], *qt_args])
    _install_signal_handlers(app)

    report: dict[str, str] = {}
    services = build_services(force_mock=args.mock, report=report)
    log.info("服务装配结果：%s", describe_services(services, report))

    if args.ask:
        # 对话自检：同样不建窗口，走真实 ChatService（含联网 / 思考开关）
        code = _run_ask(services, str(args.ask))
        shutdown_services(services)
        shutdown_logging()
        return code

    if args.list_models:
        # 模型列表自检：不建窗口
        code = _run_list_models(services, str(args.list_models), str(args.api_key or ""))
        shutdown_services(services)
        shutdown_logging()
        return code

    if args.check_tts:
        # 语音自检不建窗口：装配完成即可直接合成 + 播放
        code = _run_tts_check(services, str(args.check_tts))
        shutdown_services(services)
        shutdown_logging()
        return code

    is_web = False
    try:
        if args.ui_classic:
            window = create_main_window(services=services)
        else:
            try:
                from nexus_ai.ui.web_window import WebShellWindow  # noqa: PLC0415

                window = WebShellWindow(services, port=int(args.web_port))
                is_web = True
            except Exception:  # noqa: BLE001 - 新界面依赖缺失时仍能进经典界面
                log.exception("新界面无法加载，回退到经典界面")
                window = create_main_window(services=services)
    except Exception:  # noqa: BLE001
        log.exception("主窗口创建失败，启动终止")
        shutdown_services(services)
        shutdown_logging()
        return 1

    window.show()
    log.info("主窗口已显示（%s）", "新界面" if is_web else "经典界面")

    # 网页聊天：显示窗口后再开端口，失败只记日志，不影响桌面端
    try:
        if window.start_web_server():
            server = getattr(window, "web_server", None) or getattr(window, "_server", None)
            if server is not None:
                log.info("网页聊天入口：%s", server.status().get("local_url", ""))
    except Exception:  # noqa: BLE001
        log.exception("网页聊天启动失败")

    # 让 Python 有机会处理信号（Qt 循环里默认收不到 SIGINT）
    heartbeat = QTimer()
    heartbeat.start(500)
    heartbeat.timeout.connect(lambda: None)

    if args.smoke_exit and args.smoke_exit > 0:
        log.info("冒烟模式：%.1f 秒后自动退出", args.smoke_exit)
        QTimer.singleShot(int(args.smoke_exit * 1000), app.quit)

    exit_code = 0
    try:
        exit_code = _run_event_loop(app)
    except Exception:  # noqa: BLE001
        log.exception("应用运行期异常，退出码 1")
        exit_code = 1
    finally:
        heartbeat.stop()
        shutdown_services(services)
        log.info("Nexus AI 已退出（code=%s）", exit_code)
        shutdown_logging()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
