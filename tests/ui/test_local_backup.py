"""Settings backup: local UI controls; the global fixture isolates NEXUS_AI_HOME."""
import sqlite3
import pytest
from nexus_ai.ui.pages.settings_page import SettingsPage
from nexus_ai.ui.viewmodels.settings_vm import SettingsViewModel
from nexus_ai.db import Database
from PySide6.QtWidgets import QLabel, QGroupBox


@pytest.fixture
def page(qtbot, services):
    widget = SettingsPage(SettingsViewModel(services.settings), voice_service=services.voice)
    qtbot.addWidget(widget)
    return widget


def test_voice_voices_populated_after_async_probe(page, qtbot):
    """启动期音色列表走后台线程，回写后下拉框应包含 Mock 音色。"""
    qtbot.waitUntil(
        lambda: any("Mock Voice" in (page._voice_choice.itemText(i)) for i in range(page._voice_choice.count())),
        timeout=3000,
    )


def test_settings_explains_backup_before_use(page, tmp_path):
    card = page.findChild(QGroupBox, 'localBackup')
    assert card is not None
    text = '\n'.join(label.text() for label in card.findChildren(QLabel))
    for term in ('角色', '对话', '记忆', '附件', '未加密', '密钥', '配置', '关系', '日记', '群聊', '草稿', '日志', str(tmp_path / 'home')):
        assert term in text
    assert not card.restore_button.isEnabled()


def test_preview_then_restore_without_switching(page, tmp_path, qtbot, monkeypatch):
    import threading
    from PySide6.QtWidgets import QFileDialog
    from nexus_ai.ui.pages import backup_card
    card = page.findChild(QGroupBox, 'localBackup')
    archive = tmp_path / '我的角色.zip'
    archive.touch()
    started, release = threading.Event(), threading.Event()
    restored = []

    def inspect(path):
        assert path == archive
        started.set()
        assert release.wait(3)
        return dict(characters=2, messages=11, memories=3, attachments=4, warnings=['示例提示'])

    def restore(path, destination):
        assert path == archive and not destination.exists()
        destination.mkdir()
        restored.append(destination)

    monkeypatch.setattr(backup_card, '_inspect', inspect, raising=False)
    monkeypatch.setattr(backup_card, '_restore', restore, raising=False)
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *args: (str(archive), ''))
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *args: str(tmp_path))
    card.preview_button.click()
    try:
        qtbot.waitUntil(started.is_set, timeout=1000)
        assert not any(b.isEnabled() for b in (card.restore_button, card.export_button, card.preview_button))
    finally:
        release.set()
    qtbot.waitUntil(card.restore_button.isEnabled)
    for term in ('角色 2', '消息 11', '记忆 3', '附件 4', '示例提示'):
        assert term in card.status.text()
    assert not restored
    card.restore_button.click()
    card.restore_button.click()
    qtbot.waitUntil(lambda: 'NEXUS_AI_HOME' in card.status.text())
    assert len(restored) == 1 and restored[0].parent == tmp_path
    assert str(restored[0]) in card.status.text() and 'ZFAI.exe' in card.status.text()
    assert card.profile == tmp_path / 'home'


def test_export_only_to_new_archive(page, tmp_path, qtbot, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from nexus_ai.ui.pages import backup_card
    card = page.findChild(QGroupBox, 'localBackup')
    target = tmp_path / '我的备份.zip'
    calls = []

    def export(profile, archive):
        assert profile == tmp_path / 'home'
        calls.append(archive)
        archive.write_bytes(b'test archive')

    monkeypatch.setattr(backup_card, '_export', export, raising=False)
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *args: (str(target), ''))
    card.export_button.click()
    card.export_button.click()
    qtbot.waitUntil(lambda: '已导出' in card.status.text(), timeout=1500)
    assert calls == [target] and str(target) in card.status.text()
    card.export_button.click()
    qtbot.waitUntil(lambda: '已存在' in card.status.text())
    assert calls == [target] and target.read_bytes() == b'test archive'


def test_verified_backup_roundtrip(page, tmp_path, qtbot, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from nexus_ai.core.config import get_app_paths
    card = page.findChild(QGroupBox, 'localBackup')
    source = get_app_paths().db_path
    assert source.parent == tmp_path / 'home'
    db = Database(source)
    try:
        with db.transaction() as c:
            c.execute("insert into characters(id,name,created_at,updated_at) values('demo','小岚','now','now')")
    finally:
        db.close()
    archive = tmp_path / '测试.zip'
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *a: (str(archive), ''))
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a: (str(archive), ''))
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *a: str(tmp_path))
    card.export_button.click()
    qtbot.waitUntil(lambda: '已导出' in card.status.text())
    card.preview_button.click()
    qtbot.waitUntil(card.restore_button.isEnabled)
    assert '角色 1' in card.status.text()
    card.restore_button.click()
    qtbot.waitUntil(lambda: 'NEXUS_AI_HOME' in card.status.text())
    dest, = tmp_path.glob('ZFAI-恢复-*')
    assert get_app_paths().db_path == source
    with sqlite3.connect((dest / 'nexus.db').as_uri()+'?mode=ro', uri=True) as conn:
        assert conn.execute('select name from characters').fetchall() == [('小岚',)]
    conn.close()


@pytest.mark.parametrize('unsafe', ['active-directory', 'changed-archive'])
def test_unsafe_restore_never_starts(page, tmp_path, qtbot, monkeypatch, unsafe):
    from PySide6.QtWidgets import QFileDialog
    from nexus_ai.ui.pages import backup_card
    card = page.findChild(QGroupBox, 'localBackup')
    archive = tmp_path / '测试.zip'
    archive.touch()
    calls = []
    monkeypatch.setattr(backup_card, '_inspect', lambda p: dict(characters=0, messages=0, memories=0, attachments=0, warnings=[]))
    monkeypatch.setattr(backup_card, '_restore', lambda *args: calls.append(args))
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a: (str(archive), ''))
    card.preview_button.click()
    qtbot.waitUntil(card.restore_button.isEnabled)
    folder = card.profile if unsafe == 'active-directory' else tmp_path
    if unsafe == 'changed-archive':
        archive.write_bytes(b'changed since preview')
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *a: str(folder))
    card.restore_button.click()
    qtbot.waitUntil(lambda: '失败' in card.status.text())
    assert not calls and not card.restore_button.isEnabled() and card.preview_button.isEnabled()
    assert not list(card.profile.iterdir())
