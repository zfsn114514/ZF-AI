"""V0.2 新增功能截图：错误重试横幅（网络类）与 error 态 Provider 药丸。

用法：PYTHONPATH=src python tests/ui/screenshot_v02.py
输出：screenshots/v02_retry_banner.png / screenshots/v02_error_pill.png
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QTimer

from nexus_ai.ui.app import create_application
from nexus_ai.ui.main_window import MainWindow
from nexus_ai.ui.viewmodels.interfaces import ProviderStatus, Services
from nexus_ai.ui.viewmodels.mocks import (
    MockCharacterService,
    MockFailingChatService,
    MockProviderService,
    MockSettingsService,
    MockVoiceService,
)

OUT = ROOT / "screenshots"
OUT.mkdir(exist_ok=True)


def main() -> None:
    app = create_application([])
    services = Services(
        characters=MockCharacterService(),
        chat=MockFailingChatService(error_text="网络连接超时，请检查网络后重试", delay_ms=120),
        providers=MockProviderService(latency_ms=200),
        settings=MockSettingsService(),
        voice=MockVoiceService(),
    )
    win = MainWindow(services)
    win.resize(1280, 800)
    win.show()

    def _step1() -> None:
        # 发送一条会失败的消息
        page = win.chat_page
        page.input_bar._input.setPlainText("帮我总结一下今天的工作")
        page._send_text("帮我总结一下今天的工作")

        def _step2() -> None:
            # 等失败横幅出现
            if not page._error_banner.isVisible():
                QTimer.singleShot(100, _step2)
                return
            # ① 重试横幅（网络类错误 → 「↻ 重试」可见）
            QTimer.singleShot(150, lambda: (
                win.grab().save(str(OUT / "v02_retry_banner.png")),
                print("saved v02_retry_banner.png"),
                _step3(),
            ))

        _step2()

    def _step3() -> None:
        # ② error 态药丸（可点击）+ 关掉横幅让画面聚焦顶栏
        win.chat_page.hide_error_banner()
        win.provider_vm.status_changed.emit(
            ProviderStatus(
                state="error",
                provider_name="演示 Provider",
                detail="连接失败：地址无效或密钥被拒绝\n点击打开 Provider 配置",
            )
        )

        def _save() -> None:
            win.grab().save(str(OUT / "v02_error_pill.png"))
            print("saved v02_error_pill.png")
            app.quit()

        QTimer.singleShot(250, _save)

    QTimer.singleShot(400, _step1)
    app.exec()


if __name__ == "__main__":
    main()
