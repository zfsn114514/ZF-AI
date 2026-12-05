"""右侧角色资料：只使用合成档案。"""
from PySide6.QtCore import Qt, QSettings
from PySide6.QtWidgets import QTabWidget, QLabel, QScrollArea
from nexus_ai.ui.pages.chat_page import CharacterInfoPanel
from nexus_ai.ui.viewmodels.interfaces import Character


def example():
    return Character(id="sample", name="林舟", persona="喜欢在雨后的街头记录声音。", greeting="今天听见了什么？", tags=["声音采集师", "旅行"])


def test_keyboard_profile_sections_and_edit(qtbot):
    panel = CharacterInfoPanel()
    qtbot.addWidget(panel)
    panel.set_character(example())
    panel.show()
    tabs = panel.findChild(QTabWidget)
    assert tabs is not None, "角色资料应有独立的设定与开场白导航"
    assert [tabs.tabText(i) for i in range(tabs.count())] == ["角色设定", "开场白"]
    assert tabs.currentIndex() == 0
    tabs.tabBar().setFocus()
    qtbot.keyClick(tabs.tabBar(), Qt.Key.Key_Right)
    assert tabs.currentIndex() == 1
    assert example().greeting in [w.text() for w in tabs.currentWidget().findChildren(QLabel)]
    panel._edit_btn.setFocus()
    with qtbot.waitSignal(panel.edit_requested) as result:
        qtbot.keyClick(panel._edit_btn, Qt.Key.Key_Space)
    assert result.args[0].id == "sample"
    panel.clear_character()
    assert not panel._edit_btn.isEnabled()
    assert tabs.currentIndex() == 0
    assert example().greeting not in [w.text() for w in panel.findChildren(QLabel)]

def test_profile_tabbar_is_not_white_strip(qtbot, qapp):
    """深色主题下页签栏不能是"白底浅字"（用户看到的白色空条）。

    判据：页签栏实际渲染的平均亮度必须足够暗；否则说明 QTabBar 用了
    Fusion 默认浅色底、再叠加浅色文字，整条页签变成一块白条。
    """
    from nexus_ai.ui.theme import build_qss

    old = qapp.styleSheet()
    qapp.setStyleSheet(build_qss("dark"))
    try:
        panel = CharacterInfoPanel()
        qtbot.addWidget(panel)
        panel.set_character(example())
        panel.show()
        tabs = panel.findChild(QTabWidget)
        assert tabs is not None
        bar = tabs.tabBar()
        image = bar.grab().toImage()
        assert not image.isNull()
        total = 0.0
        count = 0
        for x in range(image.width()):
            for y in range(image.height()):
                color = image.pixelColor(x, y)
                total += (color.red() + color.green() + color.blue()) / 3
                count += 1
        assert count > 0
        mean = total / count
        assert mean < 120, f"页签栏过亮（均值 {mean:.0f}），疑似白底浅字"
    finally:
        qapp.setStyleSheet(old)


def test_width_keyboard_toggle_and_synthetic_preview(qtbot, services, tmp_path, monkeypatch):
    import os
    from nexus_ai.ui.main_window import MainWindow
    from nexus_ai.ui.pages import chat_page
    from nexus_ai.ui.theme import build_qss

    ini = str(tmp_path / "panel-test.ini")
    monkeypatch.setattr(chat_page, "QSettings", lambda: QSettings(ini, QSettings.Format.IniFormat))
    window = MainWindow(services)
    window.setStyleSheet(build_qss())
    qtbot.addWidget(window)
    window.show()
    page = window.chat_page
    panel = page.info_panel
    qtbot.waitUntil(lambda: panel._edit_btn.isEnabled())
    wide = panel.width()
    window.resize(1100, 720)
    qtbot.waitUntil(lambda: 0 < panel.width() < wide, timeout=1000)
    toggle = page._info_toggle_btn
    assert toggle.isChecked()
    toggle.setFocus()
    qtbot.keyClick(toggle, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: not panel.isVisible())
    assert not toggle.isChecked()
    window.resize(1440, 900)
    assert not panel.isVisible()
    qtbot.keyClick(toggle, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: panel.isVisible() and panel.width() == wide)
    assert toggle.isChecked()
    if output := os.getenv("NEXUS_PANEL_SCREENSHOT"):
        assert window.grab().save(output, "PNG")

