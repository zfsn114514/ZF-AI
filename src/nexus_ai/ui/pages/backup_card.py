"""Local profile portability controls; never switch the running profile."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal, Slot
from PySide6.QtWidgets import QFileDialog, QGroupBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from nexus_ai.core.config import get_app_paths


def _export(profile, archive):
    from nexus_ai.services.backup import export_profile
    return export_profile(profile, archive)


def _inspect(path):
    from nexus_ai.services.backup import inspect_backup
    return inspect_backup(path)


def _restore(path, destination):
    from nexus_ai.services.backup import restore_profile
    restore_profile(path, destination)


def _stamp(path):
    stat = path.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


class _Result(QObject):
    ready = Signal(object, str)


class _Job(QRunnable):
    def __init__(self, work):
        super().__init__()
        self.work = work
        self.result = _Result()

    def run(self):
        try:
            value = self.work()
        except Exception as exc:
            self.result.ready.emit(None, str(exc) or type(exc).__name__)
        else:
            self.result.ready.emit(value, '')


def _label(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


class BackupCard(QGroupBox):
    def __init__(self):
        super().__init__('本地备份与恢复')
        self.setObjectName('localBackup')
        self.profile = get_app_paths().data_dir
        layout = QVBoxLayout(self)
        layout.addWidget(_label('备份角色、单人对话、记忆、关系、日记和模拟生活，以及关联的本地头像、托管图片和文本附件。'))
        layout.addWidget(_label('不包含群聊、草稿、日志、应用设置、服务商配置或 API 密钥。恢复后，使用模型前请重新配置服务商。'))
        layout.addWidget(_label('备份文件未加密，能打开文件的人也能阅读你的对话和附件。请保存到只有你能访问的位置。'))
        layout.addWidget(_label(f'当前数据目录：{self.profile}'))
        row = QHBoxLayout()
        self.export_button = QPushButton('导出备份…')
        self.preview_button = QPushButton('选择备份并预览…')
        self.restore_button = QPushButton('恢复到新目录…')
        self.restore_button.setEnabled(False)
        for button in (self.export_button, self.preview_button, self.restore_button):
            row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)
        self.status = _label('先预览内容，再决定是否恢复。当前数据不会被替换。')
        layout.addWidget(self.status)
        self._preview = None
        self._operation = ''
        self.export_button.clicked.connect(self._save)
        self.preview_button.clicked.connect(self._select)
        self.restore_button.clicked.connect(self._recover)

    def _run(self, name, work):
        if self._operation:
            return
        self._operation = name
        for button in (self.export_button, self.preview_button, self.restore_button):
            button.setEnabled(False)
        self.status.setText(f'正在{name}，请稍候…')
        job = _Job(work)
        job.result.ready.connect(self._done, Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(job)

    @Slot(object, str)
    def _done(self, value, error):
        operation, self._operation = self._operation, ''
        self.export_button.setEnabled(True)
        self.preview_button.setEnabled(True)
        if error:
            self._preview = None
            self.status.setText(f'{operation}失败：{error}')
        elif operation == '导出':
            self.status.setText(f'备份已导出：{value}\n可用「选择备份并预览」检查内容。')
        elif operation == '预览':
            path, stamp, info = value
            self._preview = path, stamp
            counts = '   ·   '.join(f'{label} {info[key]}' for label, key in (
                ('角色', 'characters'), ('消息', 'messages'), ('记忆', 'memories'), ('附件', 'attachments')))
            warnings = ''.join(f'\n提示：{warning}' for warning in info['warnings'])
            self.status.setText(f'备份预览：{path}\n{counts}{warnings}\n恢复时请选择存放位置，程序会在其中新建独立目录。')
        elif operation == '恢复':
            self._preview = None
            self.status.setText(
                f'已恢复到新目录（当前数据未变）：\n{value}\n\n'
                '打开恢复的资料：先退出 ZF AI，在 ZFAI.exe 所在文件夹打开新的 PowerShell。\n'
                '① 运行：$env:NEXUS_AI_HOME = Read-Host "恢复目录"\n'
                '② 出现提示后，粘贴上方完整目录（不要加引号），按回车。\n'
                '③ 运行：.\\ZFAI.exe（源码版请在项目目录运行 python main.py）。\n'
                '返回原资料：退出程序，关闭此 PowerShell，再按原方式启动。')
        self.restore_button.setEnabled(self._preview is not None)

    def _save(self):
        filename, _ = QFileDialog.getSaveFileName(
            self, '导出为新的备份文件', f'ZFAI-备份-{datetime.now():%Y%m%d-%H%M%S}.zip',
            'ZIP 备份 (*.zip)', '', QFileDialog.Option.DontConfirmOverwrite)
        if not filename:
            return
        self._preview = None
        path = Path(filename)
        if path.suffix.lower() != '.zip':
            path = path.with_name(path.name + '.zip')
        profile = self.profile

        def export():
            if path.exists() or path.is_symlink():
                raise ValueError('文件已存在，请另选文件名。')
            if path.resolve().is_relative_to(profile):
                raise ValueError('请选择当前数据目录以外的位置。')
            _export(profile, path)
            return path

        self._run('导出', export)

    def _select(self):
        filename, _ = QFileDialog.getOpenFileName(self, '选择要预览的本地备份', '', 'ZIP 备份 (*.zip);;所有文件 (*)')
        if not filename:
            return
        self._preview = None
        path = Path(filename)

        def inspect():
            stamp = _stamp(path)
            info = _inspect(path)
            if stamp != _stamp(path):
                raise ValueError('备份文件已更改，请重新预览。')
            return path, stamp, info

        self._run('预览', inspect)

    def _recover(self):
        if not self._preview or self._operation:
            return
        parent = QFileDialog.getExistingDirectory(self, '选择存放位置（将在其中新建恢复目录）')
        if not parent:
            return
        archive, stamp = self._preview
        profile = self.profile

        def restore():
            folder = Path(parent).resolve()
            if folder.is_relative_to(profile):
                raise ValueError('请选择当前数据目录以外的位置。')
            if stamp != _stamp(archive):
                raise ValueError('备份文件已更改，请重新预览。')
            destination = folder / f'ZFAI-恢复-{datetime.now():%Y%m%d}-{uuid4().hex[:8]}'
            _restore(archive, destination)
            return destination

        self._run('恢复', restore)
