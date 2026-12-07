"""Visual-novel scene, in-scene pages and a bottom-right control cluster."""
import html
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QRectF, Qt, QSize, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QKeySequence, QPainter, QPalette, QPixmap, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout,
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSizePolicy, QTextBrowser, QTextEdit,
    QToolButton, QVBoxLayout, QWidget)

from core import APP, ROLES
from providers import SERVICES
from persona import player_name

PATHS = {
    'settings': '<path d="m10 3-1 3-3-1-2 3 2 2v4l-2 2 2 3 3-1 1 3h4l1-3 3 1 2-3-2-2v-4l2-2-2-3-3 1-1-3Z"/><circle cx="12" cy="12" r="3"/>',
    'history': '<path d="M12 5C8 2 4 3 2 4v15c3-2 7-2 10 0 3-2 7-2 10 0V4c-2-1-6-2-10 1ZM12 5v14"/>',
    'send': '<path d="m7 4 13 8-13 8V4Z"/>',
    'retry': '<path d="M20 8a9 9 0 1 0 0 8M20 3v6h-6"/>',
    'stop': '<rect x="6" y="6" width="12" height="12" rx="2"/>',
    'cancel': '<path d="m6 6 12 12M18 6 6 18"/>',
    'play': '<path d="m8 5 11 7-11 7V5Z"/>',
    'clear': '<path d="M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7M14 10v7"/>',
    'back': '<path d="m14 5-7 7 7 7M7 12h14"/>',
    'check': '<path d="m5 12 4 4L20 5"/>',
    'exit': '<path d="M12 3v9M7 5a9 9 0 1 0 10 0"/>',
}


class Scene(QWidget):
    def __init__(self):
        super().__init__()
        self.background = QPixmap(str(APP / 'assets/game-background.png'))

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.background.isNull() or not self.height():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        width, height = self.background.width(), self.background.height()
        ratio = self.width() / self.height()
        if width / height > ratio:
            cropped_width = height * ratio
            source = QRectF((width-cropped_width)/2, 0, cropped_width, height)
        else:
            cropped_height = width / ratio
            source = QRectF(0, (height-cropped_height)/2, width, cropped_height)
        painter.drawPixmap(QRectF(self.rect()), self.background, source)


class ScenePage(QWidget):
    """An overlay within the scene; it never owns a native top-level window."""
    def __init__(self, owner):
        super().__init__(owner.centralWidget())
        self.owner = owner
        self.setObjectName('sceneOverlay')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.parentWidget().installEventFilter(self)
        self.escape = QShortcut(QKeySequence('Escape'), self)
        self.escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.escape.activated.connect(self.close_page)
        self.hide()

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())
        return super().eventFilter(watched, event)

    def show_page(self):
        for page in (self.owner.settings_page, self.owner.history_page, self.owner.recordings_page):
            page.hide()
        self.owner.play_view.hide()
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.setFocus()

    def close_page(self):
        self.hide()
        self.owner.play_view.show()
        self.owner.input.setFocus()


def page_layout(page, title, subtitle):
    layout = QVBoxLayout(page)
    layout.setContentsMargins(42, 28, 32, 24)
    layout.setSpacing(20)
    heading = QHBoxLayout()
    titles = QVBoxLayout()
    title_label = QLabel(title)
    title_label.setObjectName('pageTitle')
    subtitle_label = QLabel(subtitle)
    subtitle_label.setObjectName('pageSubtitle')
    titles.addWidget(title_label)
    titles.addWidget(subtitle_label)
    heading.addLayout(titles)
    heading.addStretch()
    layout.addLayout(heading)
    return layout, heading


def page_footer(page, layout):
    footer = QHBoxLayout()
    footer.addStretch()
    back = button('back', '返回对话')
    back.setObjectName('pageBack')
    back.setFixedSize(56, 52)
    back.clicked.connect(page.close_page)
    footer.addWidget(back)
    layout.addLayout(footer)
    page.back_button = back


def icon(name, color='#d7c5a1'):
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="' + color + '" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">' + PATHS[name] + '</svg>'
    pixmap = QPixmap()
    pixmap.loadFromData(QByteArray(svg.encode()), 'SVG')
    return QIcon(pixmap)


def button(name, description, parent=None):
    result = QToolButton(parent)
    result.setIcon(icon(name))
    result.setIconSize(QSize(23, 23))
    result.setFixedSize(44, 44)
    result.setToolTip(description)
    result.setAccessibleName(description)
    result.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
    result.setCursor(Qt.CursorShape.PointingHandCursor)
    return result


def build_ui(w, input_class):
    w.setMinimumSize(830, 650)
    root = Scene()
    root.setObjectName('stage')
    w.play_view = QWidget(root)
    root_layout = QVBoxLayout(root)
    root_layout.setContentsMargins(0, 0, 0, 0)
    root_layout.addWidget(w.play_view)
    main = QVBoxLayout(w.play_view)
    main.setContentsMargins(28, 24, 28, 18)
    main.setSpacing(12)
    header = QHBoxLayout()
    brand = QLabel('V O I C E C H A T')
    brand.setObjectName('brand')
    header.addWidget(brand)
    header.addStretch()
    w.scene_role = QLabel()
    w.scene_role.setObjectName('sceneRole')
    header.addWidget(w.scene_role)
    main.addLayout(header)
    # Background comes from the game's resource copy; no character art yet.
    scene = QWidget()
    scene.setObjectName('emptyScene')
    main.addWidget(scene, 1)
    dialogue = QFrame()
    dialogue.setObjectName('dialogue')
    dialogue_layout = QVBoxLayout(dialogue)
    dialogue_layout.setContentsMargins(24, 16, 24, 14)
    w.dialogue_name = QLabel()
    w.dialogue_name.setObjectName('speaker')
    dialogue_layout.addWidget(w.dialogue_name)
    w.transcript = QTextBrowser()
    w.transcript.setObjectName('dialogueText')
    w.transcript.setMinimumHeight(90)
    w.transcript.setMaximumHeight(130)
    w.transcript.setOpenLinks(False)
    dialogue_layout.addWidget(w.transcript)
    main.addWidget(dialogue)
    bottom = QHBoxLayout()
    bottom.setSpacing(24)
    typing = QVBoxLayout()
    typing.setSpacing(6)
    w.input = input_class()
    w.input.setObjectName('messageInput')
    w.input.setPlaceholderText('在这里输入中文…    Enter 发送 · Shift+Enter 换行')
    w.input.setAcceptRichText(False)
    palette = w.input.palette()
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor('#96816c'))
    w.input.setPalette(palette)
    w.input.setFixedHeight(58)
    typing.addWidget(w.input)
    w.status = QLabel()
    w.status.setObjectName('status')
    w.status.setWordWrap(True)
    w.status.setMinimumHeight(28)
    w.status.setMaximumHeight(48)
    typing.addWidget(w.status)
    bottom.addLayout(typing, 1)
    w.controls = QWidget()
    w.controls.setObjectName('gameControls')
    controls = QGridLayout(w.controls)
    controls.setContentsMargins(0, 0, 0, 0)
    controls.setSpacing(8)
    w.open_settings = button('settings', '设置：角色、声音和 AI 服务')
    w.open_history = button('history', '历史记录')
    w.cancel = button('cancel', '取消正在生成的内容')
    w.stop = button('stop', '停止播放')
    w.send = button('send', '发送消息')
    w.exit_button = button('exit', '退出软件')
    for control, glyph, row, column in ((w.send, 'send', 0, 0), (w.stop, 'stop', 0, 1),
            (w.cancel, 'cancel', 0, 2),
            (w.open_history, 'history', 1, 0), (w.open_settings, 'settings', 1, 1),
            (w.exit_button, 'exit', 1, 2)):
        control.setObjectName('gameControl')
        control.setIcon(icon(glyph, '#50392c'))
        control.setFixedSize(46, 44)
        controls.addWidget(control, row, column)
    bottom.addWidget(w.controls, 0, Qt.AlignmentFlag.AlignBottom)
    main.addLayout(bottom)
    w.setCentralWidget(root)

    build_settings(w)
    build_history(w)
    build_recordings(w)
    w.roles.currentIndexChanged.connect(w.change_role)
    w.voice_picker.currentIndexChanged.connect(w.save_settings)
    w.memory_notes.textChanged.connect(w.save_memory_notes)
    w.reset_memory.clicked.connect(w.reset_character_memory)
    w.models.currentIndexChanged.connect(w.change_model)
    w.models.editTextChanged.connect(w.change_model)
    w.reasoning.currentIndexChanged.connect(w.save_settings)
    w.provider.currentIndexChanged.connect(w.change_provider)
    w.accounts.currentIndexChanged.connect(w.select_account)
    w.login.clicked.connect(w.start_login)
    w.logout.clicked.connect(lambda: w.run_task(lambda c, s: w.auth.sign_out(), 'logout'))
    w.refresh.clicked.connect(w.load_models)
    w.save_api.clicked.connect(w.save_api_config)
    w.open_settings.clicked.connect(w.open_settings_page)
    w.voice_refresh.clicked.connect(w.refresh_voices)
    w.open_history.clicked.connect(lambda: show_history(w))
    w.send.clicked.connect(w.send_message)
    w.input.send.connect(w.send_message)
    w.cancel.clicked.connect(w.cancel_work)
    w.stop.clicked.connect(w.stop_playback)
    w.exit_button.clicked.connect(w.close)
    w.autoplay.toggled.connect(w.save_settings)
    w.fullscreen.toggled.connect(w.set_fullscreen)
    w.fullscreen_shortcut = QShortcut(QKeySequence('F11'), w)
    w.fullscreen_shortcut.activated.connect(w.toggle_fullscreen)
    w.clear.clicked.connect(w.clear_history)
    w.set_busy(False)


def build_recordings(w):
    w.recordings_page = ScenePage(w)
    layout, heading = page_layout(w.recordings_page, '录音管理', '本机保存的对话语音')
    refresh = QPushButton('刷新')
    refresh.clicked.connect(lambda: render_recordings(w))
    heading.addWidget(refresh)
    w.recording_list = QListWidget()
    layout.addWidget(w.recording_list, 1)
    w.recording_status = QLabel()
    w.recording_status.setWordWrap(True)
    layout.addWidget(w.recording_status)
    controls = QHBoxLayout()
    w.resume_recording = QPushButton('恢复中断的任务')
    w.resume_recording.clicked.connect(w.resume_saved_speech)
    controls.addWidget(w.resume_recording)
    w.discard_recording = QPushButton('放弃中断的任务')
    w.discard_recording.clicked.connect(w.discard_saved_speech)
    controls.addWidget(w.discard_recording)
    controls.addStretch()
    play = QPushButton('播放')
    play.clicked.connect(lambda: w.play(selected_recording(w)))
    controls.addWidget(play)
    stop = QPushButton('停止播放')
    stop.clicked.connect(w.stop_playback)
    controls.addWidget(stop)
    delete = QPushButton('删除选中的录音')
    delete.clicked.connect(lambda: w.delete_recording(selected_recording(w)))
    controls.addWidget(delete)
    def update_selection(current, _previous):
        play.setEnabled(current is not None)
        delete.setEnabled(current is not None)
    w.recording_list.currentItemChanged.connect(update_selection)
    play.setEnabled(False)
    delete.setEnabled(False)
    layout.addLayout(controls)
    page_footer(w.recordings_page, layout)


def selected_recording(w):
    item = w.recording_list.currentItem()
    return item.data(Qt.ItemDataRole.UserRole) if item else None


def show_recordings(w):
    render_recordings(w)
    w.recordings_page.show_page()


def render_recordings(w):
    job = w.history.pending_speech_job()
    selected = selected_recording(w)
    w.recording_list.clear()
    for recording in w.recordings.recordings(job['output'] if job else None):
        message = recording.message
        text = ' '.join(message['text'].split()) if message else recording.path.name
        if message:
            role = ROLES.get(message['character'], {}).get('name', message['character'])
            text = f"{role} · {message['created']} · {text[:100]}"
        length = f'{recording.seconds:.2f} 秒' if recording.seconds is not None else '时长无法读取'
        item = QListWidgetItem(f'{text}\n{length} · {recording.size / 1024:.1f} KiB')
        item.setData(Qt.ItemDataRole.UserRole, str(recording.path))
        w.recording_list.addItem(item)
        if str(recording.path) == selected:
            w.recording_list.setCurrentItem(item)
    for action in (w.resume_recording, w.discard_recording):
        action.setEnabled(bool(job and not w.busy))
    if job:
        w.recording_status.setText('语音正在生成。' if w.busy else '有一条语音任务可以恢复。')
    elif not w.recording_list.count():
        w.recording_status.setText('暂无保存的录音。')
    else:
        w.recording_status.clear()
def build_settings(w):
    w.settings_page = ScenePage(w)
    w.settings_page.setObjectName('settingsOverlay')
    layout, heading = page_layout(w.settings_page, 'Settings', '角色 · 声音 · AI 服务')
    scroll = QScrollArea()
    scroll.setObjectName('settingsScroll')
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.viewport().setAutoFillBackground(False)
    container = QWidget()
    container.setObjectName('settingsContent')
    content_layout = QVBoxLayout(container)
    content_layout.setContentsMargins(0, 0, 0, 0)
    body = QWidget()
    body.setMaximumWidth(880)
    content_layout.addWidget(body, 0, Qt.AlignmentFlag.AlignHCenter)
    body.setMinimumWidth(620)
    body.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    content = QVBoxLayout(body)
    content.setSpacing(14)
    form = QFormLayout()
    form.setSpacing(12)
    w.roles = QComboBox()
    for key, role in ROLES.items():
        w.roles.addItem(role['name'], key)
    w.roles.setCurrentIndex(max(0, w.roles.findData(w.settings.get('role'))))
    form.addRow('角色', w.roles)
    w.voice_picker = QComboBox()
    w.voice_picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    for voice in w.voices:
        w.voice_picker.addItem(voice['name'], voice)
        w.voice_picker.setItemData(w.voice_picker.count()-1, voice['adapter'], Qt.ItemDataRole.ToolTipRole)
    voice_panel = QWidget()
    voice_row = QHBoxLayout(voice_panel)
    voice_row.setContentsMargins(0, 0, 0, 0)
    w.voice_refresh = QPushButton('刷新声音列表')
    w.voice_refresh.setToolTip('重新查找已配置角色的训练版本，保留当前选择。')
    voice_row.addWidget(w.voice_picker, 1)
    voice_row.addWidget(w.voice_refresh)
    form.addRow('声音模型', voice_panel)
    w.provider = QComboBox()
    for key, service in SERVICES.items():
        w.provider.addItem(service['name'], key)
    w.provider.setCurrentIndex(max(0, w.provider.findData(w.settings.get('provider', 'chatgpt'))))
    form.addRow('AI 服务', w.provider)
    w.account_panel = QWidget()
    account_row = QHBoxLayout(w.account_panel)
    account_row.setContentsMargins(0, 0, 0, 0)
    w.accounts = QComboBox()
    w.login = QPushButton('Continue with ChatGPT')
    w.logout = QPushButton('退出登录')
    account_row.addWidget(w.accounts, 1)
    account_row.addWidget(w.login)
    account_row.addWidget(w.logout)
    form.addRow(w.account_panel)
    w.api_panel = QWidget()
    api_form = QFormLayout(w.api_panel)
    api_form.setContentsMargins(0, 0, 0, 0)
    w.api_panel.setMinimumHeight(142)
    w.base_url = QLineEdit()
    w.base_url.setPlaceholderText('https://服务地址/v1')
    w.api_key = QLineEdit()
    w.api_key.setEchoMode(QLineEdit.EchoMode.Password)
    w.api_key.setPlaceholderText('在本机填写此服务的 API Key')
    w.save_api = QPushButton('保存 API 配置')
    api_form.addRow('Base URL', w.base_url)
    api_form.addRow('API Key', w.api_key)
    api_form.addRow(w.save_api)
    form.addRow(w.api_panel)
    model_panel = QWidget()
    model_row = QHBoxLayout(model_panel)
    model_row.setContentsMargins(0, 0, 0, 0)
    w.models = QComboBox()
    w.models.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    w.models.setToolTip('API 服务可直接输入模型 ID，例如 qwen4-max；预设名称不代表账号已获授权。')
    w.refresh = QPushButton('读取模型 / 测试连接')
    model_row.addWidget(w.models, 1)
    model_row.addWidget(w.refresh)
    form.addRow('聊天模型', model_panel)
    w.reasoning = QComboBox()
    w.reasoning.addItem('自动（模型默认）', None)
    form.addRow('推理设置', w.reasoning)
    w.fullscreen = QCheckBox('全屏显示（F11 切换）')
    w.fullscreen.setChecked(w.settings.get('fullscreen', False))
    form.addRow('显示', w.fullscreen)
    w.autoplay = QCheckBox('回复后自动播放语音')
    w.autoplay.setChecked(w.settings.get('autoplay', True))
    form.addRow(w.autoplay)
    w.persona_info = QLabel()
    w.persona_info.setWordWrap(True)
    form.addRow('角色资料', w.persona_info)
    w.memory_notes = QTextEdit()
    w.memory_notes.setMaximumHeight(85)
    w.memory_notes.setPlaceholderText('填写希望角色长期记住的事情（最多2000字）；仅当前角色使用。')
    form.addRow('手动记忆', w.memory_notes)
    w.memory_info = QTextBrowser()
    w.memory_info.setMaximumHeight(135)
    form.addRow('自动记忆', w.memory_info)
    w.reset_memory = QPushButton('清除当前角色的自动记忆')
    form.addRow(w.reset_memory)
    backup_controls = QHBoxLayout()
    export_backup = QPushButton('备份聊天')
    export_backup.clicked.connect(w.export_chat_backup)
    backup_controls.addWidget(export_backup)
    restore_backup = QPushButton('从备份恢复')
    restore_backup.clicked.connect(w.restore_chat_backup)
    backup_controls.addWidget(restore_backup)
    form.addRow('本地聊天', backup_controls)
    content.addLayout(form)
    w.service_note = QLabel()
    w.service_note.setWordWrap(True)
    content.addWidget(w.service_note)
    w.settings_status = QLabel()
    w.settings_status.setWordWrap(True)
    content.addWidget(w.settings_status)
    usage = QPushButton('ChatGPT 用量与授权')
    usage.clicked.connect(lambda: QDesktopServices.openUrl(QUrl('https://chatgpt.com/settings/usage')))
    content.addWidget(usage)
    content_layout.addStretch()
    scroll.setWidget(container)
    layout.addWidget(scroll, 1)
    page_footer(w.settings_page, layout)
    w.settings_page.back_button.setIcon(icon('back', '#745437'))


def build_history(w):
    w.history_page = ScenePage(w)
    layout, heading = page_layout(w.history_page, 'Back Log', '对话回顾')
    w.history_title = QLabel('对话记录')
    w.history_title.setObjectName('pageRole')
    heading.addWidget(w.history_title)
    recordings = QPushButton('录音管理')
    recordings.clicked.connect(lambda: show_recordings(w))
    heading.addWidget(recordings)
    w.clear = button('clear', '清空当前角色的对话记录')
    heading.addWidget(w.clear)
    w.clear_confirmation = QWidget()
    confirmation = QHBoxLayout(w.clear_confirmation)
    confirmation.addWidget(QLabel('清空当前角色的对话和自动记忆？手动备注和语音文件会保留。'))
    confirmation.addStretch()
    w.confirm_clear = button('check', '确认清空')
    decline = button('cancel', '保留记录')
    w.confirm_clear.clicked.connect(w.confirm_clear_history)
    decline.clicked.connect(w.clear_confirmation.hide)
    confirmation.addWidget(w.confirm_clear)
    confirmation.addWidget(decline)
    w.clear_confirmation.hide()
    layout.addWidget(w.clear_confirmation)
    body = QHBoxLayout()
    body.setContentsMargins(0, 0, 0, 0)
    body.addStretch(3)
    scroll = w.history_scroll = QScrollArea()
    scroll.setObjectName('backlogScroll')
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
    scroll.viewport().setAutoFillBackground(False)
    container = QWidget()
    container.setObjectName('backlogContent')
    w.history_rows = QVBoxLayout(container)
    w.history_rows.setContentsMargins(8, 8, 28, 24)
    w.history_rows.setSpacing(42)
    w.history_rows.setAlignment(Qt.AlignmentFlag.AlignTop)
    scroll.setWidget(container)
    body.addWidget(scroll, 8)
    layout.addLayout(body, 1)
    page_footer(w.history_page, layout)


def show_history(w):
    render_history(w)
    w.clear_confirmation.hide()
    w.history_page.show_page()
    QTimer.singleShot(0, lambda: w.history_scroll.verticalScrollBar().setValue(
        w.history_scroll.verticalScrollBar().maximum()))


def render_history(w):
    w.history_title.setText(ROLES[w.character]['name'] + ' · 对话记录')
    while w.history_rows.count():
        item = w.history_rows.takeAt(0)
        if item.widget():
            item.widget().deleteLater()
    rows = w.visible_messages()
    if not rows:
        w.history_rows.addWidget(QLabel('还没有对话记录。'))
    for row in rows:
        frame = QFrame()
        frame.setObjectName('backlogEntry')
        line = QHBoxLayout(frame)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(20)
        user = row['role'] == 'user'
        if not user:
            audio = row['audio']
            playable = bool(audio and Path(audio).is_file())
            play = button('play' if playable else 'retry', '播放这条语音' if playable else '生成这条回复的语音')
            play.setObjectName('backlogVoice')
            play.setEnabled(playable or not w.busy)
            if playable:
                play.clicked.connect(lambda checked=False, p=audio: w.play(p))
            else:
                play.clicked.connect(lambda checked=False, message=dict(row): w.synthesize_history(message))
            line.addWidget(play, 0, Qt.AlignmentFlag.AlignTop)
        else:
            line.addSpacing(44)
        content = QLabel('<span style="font-size:18px;color:#e0cda9"><b>' + html.escape(player_name() if user else ROLES[w.character]['name']) + '</b></span><br><br>' +
                         '<span style="font-size:19px">' + html.escape(row['text']).replace('\n', '<br>') + '</span>' +
                         ('<br><br><span style="font-size:15px;color:#b6b2ac">' + html.escape(row['translation']).replace('\n', '<br>') + '</span>' if row['translation'] else ''))
        content.setWordWrap(True)
        content.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        content.setToolTip(row['model'] or '')
        if row.get('context_json'):
            import json
            sources = json.loads(row['context_json']).get('story_sources',[])
            if sources:
                content.setToolTip(content.toolTip()+'\n剧情参考：'+'、'.join(sources))
        line.addWidget(content, 1)
        w.history_rows.addWidget(frame)
