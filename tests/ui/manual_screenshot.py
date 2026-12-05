"""实际运行验证：以 Mock Service 启动应用，抓取各界面截图。

用法（非 pytest 测试，手动运行）：

    QT_QPA_PLATFORM=offscreen PYTHONPATH=src python tests/ui/manual_screenshot.py

输出保存到工作区根目录 screenshots/ 下。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

# 注意：不要强制 offscreen —— Windows 离屏平台缺 CJK 字形会导致截图出现"豆腐块"。
# 如需无窗口运行，请显式设置 QT_QPA_PLATFORM=offscreen 环境变量。
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QTimer

from nexus_ai.ui.app import create_application, create_main_window
from nexus_ai.ui.dialogs.character_editor import CharacterEditorDialog
from nexus_ai.ui.dialogs.provider_config import ProviderConfigDialog

OUT = ROOT / "screenshots"
OUT.mkdir(exist_ok=True)


def main() -> None:
    app = create_application([])
    win = create_main_window()
    win.show()

    state = {"phase": 0}

    def pump(ms: int = 60) -> None:
        end = time.time() + ms / 1000
        while time.time() < end:
            app.processEvents()

    def next_phase() -> None:
        phase = state["phase"]
        state["phase"] += 1
        if phase == 0:
            # 等角色与开场白加载完，发两条消息并等流式完成
            win.chat_page.chat_vm.send("你好")
            QTimer.singleShot(2600, next_phase)
            pump(300)
        elif phase == 1:
            win.chat_page.chat_vm.send("星云的中心为什么那么亮？")
            QTimer.singleShot(3000, next_phase)
            pump(300)
        elif phase == 2:
            win.grab().save(str(OUT / "chat_main.png"))
            # 设置页
            win.switch_page(win.PAGE_SETTINGS)
            QTimer.singleShot(400, next_phase)
            pump(200)
        elif phase == 3:
            win.grab().save(str(OUT / "settings_page.png"))
            win.switch_page(win.PAGE_CHAT)
            # 角色编辑对话框
            dlg = CharacterEditorDialog(win.character_vm, character=None)
            dlg.show()
            QTimer.singleShot(400, lambda: next_dialog(dlg))
            pump(200)
        elif phase == 4:
            dlg2 = ProviderConfigDialog(win.provider_vm)
            dlg2.show()
            dlg2._on_test()  # 触发一次连接测试（后台线程，UI 保持响应）
            QTimer.singleShot(1500, lambda: next_dialog(dlg2))
            pump(200)
        elif phase == 5:
            win.close()
            app.quit()

    def next_dialog(d) -> None:
        d.grab().save(str(OUT / ("dialog_" + type(d).__name__ + ".png")))
        d.close()
        next_phase()

    QTimer.singleShot(1500, next_phase)
    app.exec()
    print("screenshots saved to", OUT)


if __name__ == "__main__":
    main()
