"""给侧边栏拍两张对比图（展开 / 折叠），用于确认新导航的观感。

用法：python tools/shot_sidebar.py
输出：项目根 侧边栏_展开.png、侧边栏_折叠.png
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# 离屏平台上 Qt 没有字体库，中文会渲染成方块；用真实 windows 平台渲染到离屏位置
os.environ.setdefault("QT_QPA_PLATFORM", "windows")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from nexus_ai.ui.main_window import MainWindow  # noqa: E402
from nexus_ai.ui.viewmodels.interfaces import Services  # noqa: E402
from nexus_ai.ui.viewmodels.mocks import (  # noqa: E402
    MockCharacterService,
    MockChatService,
    MockProviderService,
    MockSettingsService,
    MockVoiceService,
)


def make_services() -> Services:
    """优先用真实装配（界面里有真实角色），失败退回 Mock。"""
    try:
        sys.path.insert(0, str(ROOT))
        from bootstrap import build_services  # type: ignore

        services = build_services()
        if isinstance(services, Services):
            return services
    except Exception as exc:  # noqa: BLE001
        print(f"真实服务不可用，改用 Mock：{exc}")
    return Services(
        characters=MockCharacterService(),
        chat=MockChatService(chunk_delay_ms=15),
        providers=MockProviderService(latency_ms=200),
        settings=MockSettingsService(),
        voice=MockVoiceService(),
    )


def main() -> None:
    app = QApplication(sys.argv)
    window = MainWindow(make_services())
    window.resize(1280, 800)
    window.move(-3000, -3000)  # 挪到屏幕外，避免截图时打断使用
    window.show()

    shots: list[str] = []

    def grab(name: str) -> None:
        path = ROOT / name
        window.grab().save(str(path))
        shots.append(str(path))

    def step_expanded() -> None:
        grab("侧边栏_展开.png")
        window._collapse_nav.click()
        QTimer.singleShot(500, step_collapsed)

    def step_collapsed() -> None:
        grab("侧边栏_折叠.png")
        print("\n".join(shots))
        app.quit()

    QTimer.singleShot(600, step_expanded)
    app.exec()


if __name__ == "__main__":
    main()
