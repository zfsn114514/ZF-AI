"""主窗口：启动、页面切换、导航占位。"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QFrame, QPushButton

from nexus_ai.ui.main_window import MainWindow


def test_startup_creates_no_eager_dialogs(window):
    """启动期不应提前实例化任何顶层对话框（旧实现会多出隐藏的原生窗口）。

    设备自检 / 快速导航等对话框必须按需懒加载：主窗口构造完成时它们
    还不存在，避免在 Windows 上先注册一批顶层窗口、主窗口显示后才消失。
    """
    dialogs = [w for w in QApplication.topLevelWidgets() if isinstance(w, QDialog)]
    assert dialogs == [], f"启动期出现了提前创建的对话框：{[type(d).__name__ for d in dialogs]}"


def test_window_starts(window):
    assert window.windowTitle() == "ZF AI"
    # 8 页（V0.2.3：对话 / 记忆 / 关系 / 日记 / 时间线 / 人格调试器 / 实时语音 / 设置）
    assert window.stack.count() == 8
    assert window.stack.currentIndex() == MainWindow.PAGE_CHAT
    assert window.isVisible()


def test_page_switch_roundtrip(window, qtbot):
    qtbot.mouseClick(window._settings_nav, Qt.MouseButton.LeftButton)
    assert window.stack.currentIndex() == MainWindow.PAGE_SETTINGS
    qtbot.mouseClick(window._chat_nav, Qt.MouseButton.LeftButton)
    assert window.stack.currentIndex() == MainWindow.PAGE_CHAT


def test_voice_page_survives_navigation_roundtrip(window, qtbot):
    window.switch_page(MainWindow.PAGE_VOICE)
    qtbot.wait(150)
    assert window.stack.currentWidget() is window.voice_page
    assert window.voice_page.isVisible()

    window.switch_page(MainWindow.PAGE_SETTINGS)
    qtbot.wait(150)
    assert window.settings_page.isVisible()

    window.switch_page(MainWindow.PAGE_VOICE)
    qtbot.wait(150)
    assert window.stack.currentWidget() is window.voice_page
    assert window.voice_page.isVisible()
    assert window._page_fade.opacity() == 1.0


def test_all_navigation_pages_reachable(window, qtbot):
    """7 个导航项全部可点，切换到对应页面（V0.2 验收：无灰色占位）。"""
    non_placeholder = [
        (window._chat_nav, MainWindow.PAGE_CHAT),
        (window._memory_nav, MainWindow.PAGE_MEMORY),
        (window._relationship_nav, MainWindow.PAGE_RELATIONSHIP),
        (window._journal_nav, MainWindow.PAGE_JOURNAL),
        (window._timeline_nav, MainWindow.PAGE_TIMELINE),
        (window._persona_nav, MainWindow.PAGE_PERSONA),
        (window._settings_nav, MainWindow.PAGE_SETTINGS),
    ]
    for button, index in non_placeholder:
        assert button.isEnabled(), "导航项不应是灰色占位"
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        assert window.stack.currentIndex() == index
        assert window.stack.currentWidget() is not None


def test_future_module_placeholders_disabled(window, qtbot):
    """未实现页面不放没有行为的按钮占位。"""
    nav = window._chat_nav.parentWidget()
    disabled = [
        b for b in nav.findChildren(QPushButton) if not b.isEnabled()
    ]
    assert not any("性能监控" in b.text() for b in disabled)


def test_status_bar_reflects_provider(window):
    assert "已连接" in window.statusBar().currentMessage() or \
        window.provider_vm.status.state == "connected"


def test_theme_selection_applies_light_palette_immediately(window, qtbot):
    combo = window.settings_page._theme_combo
    nav = window.findChild(QFrame, "navBar")
    assert nav is not None

    def nav_background() -> str:
        return nav.grab().toImage().pixelColor(5, 5).name().lower()

    combo.setCurrentIndex(combo.findData("light"))
    qtbot.wait(50)
    light_stylesheet = QApplication.instance().styleSheet()
    assert "#F4F1F8" in light_stylesheet
    assert nav_background() == "#e9e4f0"
    qtbot.waitUntil(lambda: window.settings_vm.get("ui.theme", "dark") == "light", timeout=3000)
    combo.setCurrentIndex(combo.findData("dark"))
    qtbot.wait(50)
    assert "#F4F1F8" not in QApplication.instance().styleSheet()
    assert nav_background() == "#121820"


def test_character_info_panel_collapses_and_expands(window, qtbot):
    page = window.chat_page
    qtbot.mouseClick(page._info_toggle_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: page.info_panel.maximumWidth() == 0, timeout=1000)
    assert page._info_toggle_btn.text() == "显示介绍"
    qtbot.mouseClick(page._info_toggle_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(
        lambda: page.info_panel.maximumWidth() == 280, timeout=1000
    )
    assert page._info_toggle_btn.text() == "收起介绍"


def test_journal_interval_setting_is_persisted(window, qtbot):
    setting = window.settings_page._journal_interval
    setting.setValue(45)
    qtbot.waitUntil(
        lambda: window.settings_vm.get("journal.interval_minutes", 60) == 45,
        timeout=3000,
    )
