"""Settings controls for application updates."""
from threading import Event

import httpx
from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget

import updates


class UpdateTask(QThread):
    progress = Signal(int)

    def __init__(self, action, parent):
        super().__init__(parent)
        self.action = action
        self.cancel = Event()
        self.result = None
        self.error = ''

    def run(self):
        try:
            self.result = self.action(self.cancel, self.progress.emit)
        except httpx.HTTPStatusError as error:
            self.error = f'更新服务器返回 HTTP {error.response.status_code}。'
        except httpx.TimeoutException:
            self.error = '连接更新服务器超时。'
        except httpx.RequestError:
            self.error = '无法连接更新服务器或下载中断。请检查网络后重试。'
        except httpx.InvalidURL:
            self.error = '更新服务器或安装包地址无效。'
        except (OSError, ValueError) as error:
            self.error = str(error)


class UpdatePanel(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.release = None
        self.installer = None
        self.task = None
        self.on_success = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.addWidget(QLabel(f'当前版本  {updates.VERSION}'))
        self.status = QLabel()
        self.notes = QLabel()
        for label in (self.status, self.notes):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(label)
            label.hide()
        self.progress = QProgressBar()
        layout.addWidget(self.progress)
        self.progress.hide()
        row = QHBoxLayout()
        self.check_button = QPushButton('检查更新')
        self.install_button = QPushButton('下载并安装')
        self.check_button.clicked.connect(self.check)
        self.install_button.clicked.connect(self.download_or_install)
        self.install_button.hide()
        row.addWidget(self.check_button)
        row.addWidget(self.install_button)
        row.addStretch()
        layout.addLayout(row)

    def message(self, text):
        self.status.setText(text)
        self.status.show()

    def start(self, action, success):
        self.check_button.setEnabled(False)
        self.install_button.setEnabled(False)
        self.on_success = success
        self.task = UpdateTask(action, self)
        self.task.progress.connect(self.progress.setValue)
        self.task.finished.connect(self.finish)
        self.task.start()

    def finish(self):
        task, self.task = self.task, None
        self.check_button.setEnabled(True)
        self.install_button.setEnabled(True)
        if self.owner.closing:
            self.owner.close()
        elif task.error:
            self.progress.hide()
            self.message(f'更新失败。{task.error}')
        else:
            self.on_success(task.result)
        task.deleteLater()

    def check(self):
        if self.task:
            return
        self.release = self.installer = None
        self.install_button.hide()
        self.notes.hide()
        self.progress.hide()
        self.message('正在检查更新…')
        self.start(lambda cancel, progress: updates.check_for_update(), self.show_release)

    def show_release(self, release):
        self.release = release
        if release is None:
            self.message('当前已是最新版本。')
            return
        self.message(f'发现新版 {release.version}')
        self.notes.setText(release.notes)
        self.notes.setVisible(bool(release.notes))
        if updates.installed_copy():
            self.install_button.setText('下载并安装')
            self.install_button.show()
        else:
            self.message(f'发现新版 {release.version}。应用内安装适用于已安装的版本。')

    def download_or_install(self):
        if self.task or not self.release:
            return
        if self.installer:
            self.install()
            return
        release = self.release
        self.message(f'正在下载 {release.version}…')
        self.progress.setValue(0)
        self.progress.show()

        def download(cancel, report):
            return updates.download_update(release, lambda done, total: report(done * 100 // total), cancel)

        self.start(download, self.ready_to_install)

    def ready_to_install(self, path):
        self.installer = path
        self.install_button.setText('安装更新')
        self.install()

    def install(self):
        if self.owner.busy or self.owner.letter_task:
            self.message('下载和校验已完成。当前任务结束后可安装更新。')
            return
        try:
            updates.start_installer(self.installer)
        except (OSError, ValueError) as error:
            self.message(f'无法启动安装程序。{error}')
            return
        self.owner.close()
