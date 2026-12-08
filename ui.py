"""Visual-novel scene, in-scene pages and a bottom-right control cluster."""
import html
from math import pi, sin
from pathlib import Path

from PySide6.QtCore import QByteArray, QEasingCurve, QEvent, QRectF, Qt, QSize, QTimer, QUrl, Signal, QVariantAnimation
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout,
    QFrame, QGraphicsDropShadowEffect, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSizePolicy, QTextBrowser, QTextEdit,
    QTabWidget, QSlider, QProgressBar, QToolButton, QVBoxLayout, QWidget)

from core import APP, ROLES
from providers import SERVICES
from persona import player_name
from profile_paths import USER_ASSETS
from stories import STAGES, next_stage
from update_panel import UpdatePanel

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
    'letter': '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m4 7 8 6 8-6"/>',
    'bond': '<path d="M12 20 4 12C0 6 7 2 12 8c5-6 12-2 8 4Z"/>',
}


class Scene(QWidget):
    clicked = Signal(object)

    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.set_art(None,None)

    def mouseReleaseEvent(self, event):
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            event.accept()
            self.clicked.emit(event.button())
        else:
            super().mouseReleaseEvent(event)

    def set_art(self, background, portrait):
        if getattr(self, '_art_paths', None) == (background, portrait):
            return
        self._art_paths = (background, portrait)
        self.background = QPixmap(str(background or USER_ASSETS / 'game-background.png'))
        self.portrait = QPixmap(str(portrait)) if portrait else QPixmap()
        self.portrait_source = QRectF(self.portrait.rect())
        if not self.portrait.isNull() and self.portrait.hasAlphaChannel():
            alpha = self.portrait.toImage().convertToFormat(QImage.Format.Format_Alpha8)
            pixels = alpha.constBits()
            stride = alpha.bytesPerLine()
            for row in range(alpha.height() - 1, -1, -1):
                start = row * stride
                if pixels[start:start + alpha.width()].tobytes().rstrip(b'\0'):
                    self.portrait_source.setHeight(row + 1)
                    break
        self.update()

    def portrait_target(self):
        source = self.portrait_source
        if source.isEmpty():
            return QRectF()
        height = self.height() * 1.12
        width = height * source.width() / source.height()
        return QRectF((self.width() - width) / 2, self.height() * .09, width, height)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.height():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        width, height = self.background.width(), self.background.height()
        ratio = self.width() / self.height()
        if width and height:
            if width / height > ratio:
                cropped_width = height * ratio
                source = QRectF((width-cropped_width)/2, 0, cropped_width, height)
            else:
                cropped_height = width / ratio
                source = QRectF(0, (height-cropped_height)/2, width, cropped_height)
            painter.drawPixmap(QRectF(self.rect()), self.background, source)
        if not self.portrait.isNull():
            painter.drawPixmap(self.portrait_target(), self.portrait, self.portrait_source)


class LetterArrival(QWidget):
    accepted = Signal()

    def __init__(self, scene):
        super().__init__(scene)
        self.key = None
        self.setAccessibleName('收下今日来信')
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        scene.installEventFilter(self)
        self.envelope = QLabel(self)
        self.envelope.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.envelope.setScaledContents(True)
        self.envelope.setPixmap(QPixmap(str(APP / 'assets/daily_letter_watercolor.png')))
        shadow = QGraphicsDropShadowEffect(self.envelope)
        shadow.setBlurRadius(26)
        shadow.setColor(QColor(56, 41, 30, 165))
        shadow.setOffset(3, 9)
        self.envelope.setGraphicsEffect(shadow)
        self.flight = QVariantAnimation(self)
        self.flight.setStartValue(0.0)
        self.flight.setEndValue(1.0)
        self.flight.setDuration(1050)
        self.flight.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.flight.valueChanged.connect(self.position_envelope)
        self.hide()

    def present(self, key):
        self.key = key
        self.setGeometry(self.parentWidget().rect())
        self.position_envelope(0.0)
        self.show()
        self.raise_()
        self.setFocus()
        self.flight.start()

    def dismiss(self):
        self.flight.stop()
        self.hide()
        self.key = None

    def position_envelope(self, progress):
        width = min(round(self.width() * .58), self.height(), 380)
        pixmap = self.envelope.pixmap()
        height = round(width * pixmap.height() / max(1, pixmap.width()))
        remaining = 1 - progress
        x = (self.width() - width) / 2 - ((self.width() + width) / 2 + 24) * remaining
        y = (self.height() - height) / 2 + (sin(progress * 2 * pi) * 24 - 46) * remaining
        self.envelope.setGeometry(round(x), round(y), width, height)

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize and self.key:
            self.setGeometry(watched.rect())
            self.position_envelope(self.flight.currentValue())
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event):
        event.accept()

    def mouseReleaseEvent(self, event):
        event.accept()
        if event.button() == Qt.MouseButton.LeftButton:
            self.accepted.emit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()
            self.accepted.emit()
        else:
            super().keyPressEvent(event)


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
        for page in (self.owner.settings_page, self.owner.history_page, self.owner.recordings_page,
                     self.owner.letter_page, self.owner.bond_page):
            page.hide()
        self.owner.play_view.hide()
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.setFocus()

    def close_page(self):
        self.hide()
        self.owner.play_view.show()
        if not self.owner.maybe_show_letter():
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


def scene_control(name, description):
    control = button(name, description)
    control.setObjectName('gameControl')
    control.setIcon(icon(name, '#50392c'))
    control.setFixedSize(44, 40)
    return control


def build_ui(w, input_class):
    w.setMinimumSize(830, 650)
    root = Scene()
    root.setObjectName('stage')
    w.play_view = QWidget(root)
    root_layout = QVBoxLayout(root)
    root_layout.setContentsMargins(0, 0, 0, 0)
    root_layout.addWidget(w.play_view)
    main = QVBoxLayout(w.play_view)
    main.setContentsMargins(0, 22, 0, 0)
    main.setSpacing(6)
    header = QHBoxLayout()
    header.setContentsMargins(28, 0, 28, 0)
    brand = QLabel('V O I C E C H A T')
    brand.setObjectName('brand')
    header.addWidget(brand)
    header.addStretch()
    letter = scene_control('letter','今日来信')
    letter.clicked.connect(lambda: show_letter(w))
    header.addWidget(letter)
    bond = scene_control('bond','关系手账')
    bond.clicked.connect(lambda: show_bond(w))
    header.addWidget(bond)
    main.addLayout(header)
    scene = QWidget()
    scene.setObjectName('emptyScene')
    main.addWidget(scene, 1)
    dialogue = QFrame()
    w.dialogue_panel = dialogue
    dialogue.setObjectName('dialogue')
    dialogue.setMaximumHeight(166)
    panel_layout = QHBoxLayout(dialogue)
    panel_layout.setContentsMargins(46, 8, 38, 8)
    panel_layout.setSpacing(12)
    dialogue_layout = QVBoxLayout()
    dialogue_layout.setSpacing(4)
    panel_layout.addLayout(dialogue_layout, 1)
    w.dialogue_name = QLabel()
    w.dialogue_name.setObjectName('speaker')
    dialogue_layout.addWidget(w.dialogue_name)
    w.transcript = QTextBrowser()
    w.transcript.setObjectName('dialogueText')
    w.transcript.setMinimumHeight(58)
    w.transcript.setMaximumHeight(87)
    w.transcript.setOpenLinks(False)
    dialogue_layout.addWidget(w.transcript, 1)
    input_separator = QFrame()
    input_separator.setObjectName('inputSeparator')
    input_separator.setFixedHeight(1)
    dialogue_layout.addWidget(input_separator)
    w.input = input_class()
    w.input.setObjectName('messageInput')
    w.input.setPlaceholderText('在这里输入消息…')
    w.input.setToolTip('Enter 发送 · Shift+Enter 换行')
    w.input.setAcceptRichText(False)
    w.input.setFixedHeight(42)
    dialogue_layout.addWidget(w.input)
    for text_widget in (w.dialogue_name, w.transcript, w.input.viewport()):
        shadow = QGraphicsDropShadowEffect(text_widget)
        shadow.setColor(QColor(38, 25, 17, 245))
        shadow.setOffset(0, 1)
        shadow.setBlurRadius(5)
        text_widget.setGraphicsEffect(shadow)
    w.status = QLabel()
    w.status.setObjectName('status')
    w.status.setWordWrap(True)
    w.status.setTextFormat(Qt.TextFormat.PlainText)
    w.status.setMinimumHeight(18)
    w.status.setMaximumHeight(34)
    shadow = QGraphicsDropShadowEffect(w.status)
    shadow.setColor(QColor('#241710'))
    shadow.setOffset(0, 1)
    shadow.setBlurRadius(5)
    w.status.setGraphicsEffect(shadow)
    w.controls = QWidget(dialogue)
    w.controls.setObjectName('gameControls')
    controls = QGridLayout(w.controls)
    controls.setContentsMargins(0, 0, 0, 0)
    controls.setSpacing(6)
    w.open_settings = scene_control('settings', '设置：角色、声音和 AI 服务')
    w.open_history = scene_control('history', '历史记录')
    w.cancel = scene_control('cancel', '取消正在生成的内容')
    w.stop = scene_control('stop', '停止播放')
    w.send = scene_control('send', '发送消息')
    w.exit_button = scene_control('exit', '退出软件')
    for control, row, column in ((w.send, 0, 0), (w.stop, 0, 1), (w.cancel, 0, 2),
            (w.open_history, 1, 0), (w.open_settings, 1, 1), (w.exit_button, 1, 2)):
        controls.addWidget(control, row, column)
    panel_layout.addWidget(w.controls, 0, Qt.AlignmentFlag.AlignVCenter)
    w.chat_backdrop = QFrame()
    w.chat_backdrop.setObjectName('chatBackdrop')
    backdrop_layout = QVBoxLayout(w.chat_backdrop)
    backdrop_layout.setContentsMargins(0, 0, 0, 12)
    backdrop_layout.setSpacing(6)
    backdrop_layout.addWidget(dialogue)
    status_row = QHBoxLayout()
    status_row.setContentsMargins(28, 0, 28, 0)
    status_row.addWidget(w.status)
    backdrop_layout.addLayout(status_row)
    main.addWidget(w.chat_backdrop)
    w.setCentralWidget(root)
    root.clicked.connect(w.scene_clicked)
    w.letter_arrival = LetterArrival(root)
    w.letter_arrival.accepted.connect(w.accept_arriving_letter)

    build_settings(w)
    build_history(w)
    build_recordings(w)
    build_stories(w)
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


class StorySwitch(QCheckBox):
    def __init__(self, label):
        super().__init__()
        self.setAccessibleName(label)
        self.setFixedSize(46, 26)

    def hitButton(self, position):
        return self.rect().contains(position)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(1, 1, 44, 24)
        checked = self.isChecked()
        painter.setOpacity(1 if self.isEnabled() else .45)
        painter.setPen(QPen(QColor('#78573d' if checked else '#b29d85'), 1))
        painter.setBrush(QColor('#78573d' if checked else '#f0e4d3'))
        painter.drawRoundedRect(track, 12, 12)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor('#fff9ef' if checked else '#b29d85'))
        painter.drawEllipse(QRectF(23, 4, 18, 18) if checked else QRectF(6, 6, 14, 14))
        if self.hasFocus():
            painter.setPen(QPen(QColor('#513e2e'), 1, Qt.PenStyle.DotLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(track, 12, 12)


def story_page(w, title):
    page = ScenePage(w)
    page.setObjectName('storyOverlay')
    layout = QVBoxLayout(page)
    layout.setContentsMargins(16, 16, 16, 16)
    layout.setSpacing(10)
    header = QHBoxLayout()
    heading = QLabel(title)
    heading.setObjectName('storyHeading')
    header.addWidget(heading, 1)
    back = QToolButton()
    back.setObjectName('storyBack')
    back.setText('‹')
    back.setToolTip('返回对话')
    back.setAccessibleName('返回对话')
    back.setFixedSize(40, 40)
    back.clicked.connect(page.close_page)
    header.addWidget(back)
    page.back_button = back
    layout.addLayout(header)
    scroll = QScrollArea()
    scroll.setObjectName('storyScroll')
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    panel = QWidget()
    panel.setObjectName('storyContent')
    content = QVBoxLayout(panel)
    content.setContentsMargins(0, 0, 0, 0)
    content.setSpacing(10)
    content.setAlignment(Qt.AlignmentFlag.AlignTop)
    scroll.setWidget(panel)
    layout.addWidget(scroll, 1)
    return page, content


def build_stories(w):
    w.letter_page, layout = story_page(w, '今日来信')
    w.letter_meta = QLabel()
    w.letter_meta.setObjectName('storySmall')
    w.letter_title = QLabel()
    w.letter_title.setObjectName('storyTitle')
    w.letter_body = QLabel()
    w.letter_translation = QLabel()
    w.letter_translation.setObjectName('letterTranslation')
    w.letter_status = QLabel()
    w.letter_status.setObjectName('storySmall')
    for label in (w.letter_meta, w.letter_title, w.letter_body, w.letter_translation, w.letter_status):
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
    controls = QHBoxLayout()
    w.generate_letter = QPushButton('生成今日来信')
    w.generate_letter.clicked.connect(lambda: w.request_letter())
    w.play_letter = QPushButton('打开来信')
    w.play_letter.clicked.connect(w.open_or_play_letter)
    w.letter_voice_status = QLabel('语音生成中')
    w.letter_voice_status.setObjectName('storySmall')
    w.talk_letter = QPushButton('聊这件事')
    w.talk_letter.setProperty('storyAction', 'filled')
    w.talk_letter.clicked.connect(lambda: w.choose_story_topic('letter'))
    for widget in (w.generate_letter, w.play_letter, w.letter_voice_status, w.talk_letter):
        controls.addWidget(widget)
    controls.addStretch()
    layout.addLayout(controls)

    w.bond_page, layout = story_page(w, '关系手账')
    w.bond_label = QLabel()
    w.bond_label.setObjectName('storyTitle')
    layout.addWidget(w.bond_label)
    w.bond_score_label = QLabel()
    layout.addWidget(w.bond_score_label)
    w.bond_score = QProgressBar()
    w.bond_score.setRange(0,1000)
    w.bond_score.setTextVisible(False)
    w.bond_score.setFixedHeight(4)
    layout.addWidget(w.bond_score)
    growth = QHBoxLayout()
    growth.addWidget(QLabel('允许关系成长'), 1)
    w.bond_growth = StorySwitch('允许关系成长')
    w.bond_growth.toggled.connect(lambda value: w.adjust_bond('growth',value))
    growth.addWidget(w.bond_growth)
    layout.addLayout(growth)
    w.bond_prompt = QLabel()
    w.bond_prompt.setWordWrap(True)
    layout.addWidget(w.bond_prompt)
    w.bond_talk = QPushButton('聊聊关系')
    w.bond_talk.clicked.connect(lambda: w.choose_story_topic('bond'))
    w.bond_confirm = QPushButton('确认下一阶段')
    w.bond_confirm.setProperty('storyAction', 'filled')
    w.bond_confirm.clicked.connect(w.advance_bond)
    w.bond_defer = QPushButton('暂缓')
    w.bond_defer.setProperty('storyAction', 'text')
    w.bond_defer.clicked.connect(lambda: w.adjust_bond('deferred',not w.stories.state(w.story_scope())['deferred']))
    for button_widget in (w.bond_talk, w.bond_confirm, w.bond_defer):
        layout.addWidget(button_widget, 0, Qt.AlignmentFlag.AlignLeft)
    w.shared_stories_heading = QLabel('共同经历')
    w.shared_stories_heading.setObjectName('storyTitle')
    layout.addWidget(w.shared_stories_heading)
    w.shared_stories = QLabel()
    w.shared_stories.setObjectName('storySmall')
    w.shared_stories.setTextFormat(Qt.TextFormat.PlainText)
    w.shared_stories.setWordWrap(True)
    layout.addWidget(w.shared_stories)


def show_letter(w):
    render_letter(w)
    w.letter_page.show_page()
    letter = w.today_letter()
    if not letter:
        w.request_letter(automatic=True)


def render_letter(w):
    letter = w.today_letter()
    opened = bool(letter and letter['opened'])
    loading = w.letter_task is not None
    speaking = w.speech_job and letter and w.speech_job.get('letter_key') == [w.story_scope(), letter['day']]
    playable = bool(letter and letter['audio'] and Path(letter['audio']).is_file())
    w.generate_letter.setVisible(not letter and not loading)
    w.generate_letter.setEnabled(not w.busy and not loading)
    w.play_letter.setVisible(bool(letter) and (playable or (opened and not speaking and bool(w.letter_error))))
    w.play_letter.setEnabled(not w.busy)
    w.letter_voice_status.setVisible(bool(speaking))
    w.talk_letter.setVisible(bool(letter))
    w.talk_letter.setEnabled(not w.busy)
    suffix = f" · 续篇 {letter['episode']}/3" if letter and letter['episode'] > 1 else ''
    w.letter_meta.setText(f"{letter['day']} · {ROLES[w.character]['name']}{suffix}" if letter else '')
    w.letter_meta.setVisible(bool(letter))
    w.letter_title.setText(letter['title'] if letter else '')
    w.letter_title.setVisible(bool(letter and letter['title'] != letter['zh']))
    w.letter_body.setText(letter['ja'] if letter else '')
    w.letter_body.setVisible(bool(letter))
    w.letter_translation.setText(letter['zh'] if letter else '')
    w.letter_translation.setVisible(bool(letter and letter['zh']))
    w.play_letter.setText('播放来信' if playable else '重试语音')
    status = '正在写今天的来信…' if loading else w.letter_error
    if not letter and not status:
        status = '今天的来信还没生成。'
    w.letter_status.setText(status)
    w.letter_status.setVisible(bool(status))


def show_bond(w):
    render_bond(w)
    w.bond_page.show_page()


def render_bond(w):
    scope = w.story_scope()
    state = w.stories.state(scope)
    candidate = next_stage(state)
    offered = candidate if not state['deferred'] else None
    w.bond_label.setText(f"{ROLES[w.character]['name']} · {STAGES[state['stage']]}")
    w.bond_score.setValue(state['score'])
    w.bond_score_label.setText(f"好感度 {state['score']} / 1000")
    w.bond_growth.blockSignals(True)
    w.bond_growth.setChecked(bool(state['growth']))
    w.bond_growth.blockSignals(False)
    w.bond_growth.setEnabled(not w.busy)
    partner = offered == len(STAGES) - 1
    w.bond_prompt.setText('可以聊聊彼此的心意。' if partner else '可以聊聊你们现在的相处方式。')
    w.bond_prompt.setVisible(offered is not None)
    w.bond_talk.setVisible(offered is not None)
    w.bond_talk.setEnabled(not w.busy)
    w.bond_confirm.setVisible(offered is not None and bool(state['discussed']))
    w.bond_confirm.setText('确认成为恋人' if partner else
                           f'确认进入{STAGES[offered]}阶段' if offered is not None else '确认下一阶段')
    w.bond_confirm.setEnabled(not w.busy)
    w.bond_defer.setVisible(candidate is not None)
    w.bond_defer.setText('重新考虑关系话题' if state['deferred'] else '继续做朋友' if partner else '以后再聊')
    w.bond_defer.setEnabled(not w.busy)
    memories = w.stories.shared(scope)
    w.shared_stories_heading.setVisible(bool(memories))
    w.shared_stories.setVisible(bool(memories))
    w.shared_stories.setText('\n\n'.join(f"{story['day']} · {story['title']}" for story in memories))


def build_settings(w):
    w.settings_page = ScenePage(w)
    w.settings_page.setObjectName('settingsOverlay')
    layout, heading = page_layout(w.settings_page, 'Settings', '角色 · 声音 · AI 服务')
    tabs = QTabWidget()
    layout.addWidget(tabs, 1)

    def settings_tab(title):
        scroll = QScrollArea()
        scroll.setObjectName('settingsScroll')
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setAutoFillBackground(False)
        panel = QWidget()
        panel.setObjectName('settingsContent')
        content = QVBoxLayout(panel)
        content.setSpacing(14)
        form = QFormLayout()
        form.setSpacing(12)
        content.addLayout(form)
        scroll.setWidget(panel)
        tabs.addTab(scroll,title)
        return content, form

    api_content, api = settings_tab('AI 服务')
    role_content, role = settings_tab('角色与记忆')
    voice_content, voice_form = settings_tab('语音')
    display_content, display = settings_tab('显示')
    data_content, data = settings_tab('数据与来信')
    w.roles = QComboBox()
    for key, profile in ROLES.items():
        w.roles.addItem(profile['name'], key)
    w.roles.setCurrentIndex(max(0, w.roles.findData(w.settings.get('role'))))
    role.addRow('角色', w.roles)
    w.voice_picker = QComboBox()
    w.voice_picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    voice_panel = QWidget()
    voice_row = QHBoxLayout(voice_panel)
    voice_row.setContentsMargins(0, 0, 0, 0)
    w.voice_refresh = QPushButton('刷新声音列表')
    w.voice_refresh.setToolTip('重新查找已配置角色的训练版本，保留当前选择。')
    voice_row.addWidget(w.voice_picker, 1)
    voice_row.addWidget(w.voice_refresh)
    voice_form.addRow('声音模型', voice_panel)
    w.provider = QComboBox()
    for key, service in SERVICES.items():
        w.provider.addItem(service['name'], key)
    w.provider.setCurrentIndex(max(0, w.provider.findData(w.settings.get('provider', 'chatgpt'))))
    api.addRow('AI 服务', w.provider)
    w.account_panel = QWidget()
    account_row = QHBoxLayout(w.account_panel)
    account_row.setContentsMargins(0, 0, 0, 0)
    w.accounts = QComboBox()
    w.login = QPushButton('Continue with ChatGPT')
    w.logout = QPushButton('退出登录')
    account_row.addWidget(w.accounts, 1)
    account_row.addWidget(w.login)
    account_row.addWidget(w.logout)
    api.addRow(w.account_panel)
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
    api.addRow(w.api_panel)
    model_panel = QWidget()
    model_row = QHBoxLayout(model_panel)
    model_row.setContentsMargins(0, 0, 0, 0)
    w.models = QComboBox()
    w.models.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    w.models.setToolTip('API 服务可直接输入模型 ID，例如 qwen4-max；预设名称不代表账号已获授权。')
    w.refresh = QPushButton('读取模型 / 测试连接')
    model_row.addWidget(w.models, 1)
    model_row.addWidget(w.refresh)
    api.addRow('聊天模型', model_panel)
    w.reasoning = QComboBox()
    w.reasoning.addItem('自动（模型默认）', None)
    api.addRow('推理设置', w.reasoning)
    w.fullscreen = QCheckBox('全屏显示（F11 切换）')
    w.fullscreen.setChecked(w.settings.get('fullscreen', False))
    display.addRow('显示', w.fullscreen)
    w.autoplay = QCheckBox('回复后自动播放语音')
    w.autoplay.setChecked(w.settings.get('autoplay', True))
    voice_form.addRow(w.autoplay)
    w.persona_info = QLabel()
    w.persona_info.setWordWrap(True)
    role.addRow('角色资料', w.persona_info)
    w.memory_notes = QTextEdit()
    w.memory_notes.setMaximumHeight(85)
    w.memory_notes.setPlaceholderText('填写希望角色长期记住的事情（最多2000字）；仅当前角色使用。')
    role.addRow('手动记忆', w.memory_notes)
    w.memory_info = QTextBrowser()
    w.memory_info.setMaximumHeight(135)
    role.addRow('自动记忆', w.memory_info)
    w.reset_memory = QPushButton('清除当前角色的自动记忆')
    role.addRow(w.reset_memory)
    backup_controls = QHBoxLayout()
    export_backup = QPushButton('备份聊天')
    export_backup.clicked.connect(w.export_chat_backup)
    backup_controls.addWidget(export_backup)
    restore_backup = QPushButton('从备份恢复')
    restore_backup.clicked.connect(w.restore_chat_backup)
    backup_controls.addWidget(restore_backup)
    data.addRow('本地聊天', backup_controls)
    w.service_note = QLabel()
    w.service_note.setWordWrap(True)
    api_content.addWidget(w.service_note)
    usage = QPushButton('ChatGPT 用量与授权')
    usage.clicked.connect(lambda: QDesktopServices.openUrl(QUrl('https://chatgpt.com/settings/usage')))
    api_content.addWidget(usage)

    w.portrait_enabled = QCheckBox('显示立绘')
    w.portrait_enabled.setChecked(w.settings.get('portrait',True))
    display.addRow(w.portrait_enabled)
    w.backgrounds = QComboBox()
    w.backgrounds.addItem('自动选择背景',None)
    saved_background = w.settings.get('background')
    for index, path in enumerate(w.appearance.backgrounds, 1):
        w.backgrounds.addItem(f'背景 {index}',str(path))
    w.backgrounds.setCurrentIndex(max(0,w.backgrounds.findData(saved_background)))
    display.addRow('背景',w.backgrounds)
    w.outfits = QComboBox()
    display.addRow('服装',w.outfits)
    w.expressions = QComboBox()
    w.expressions.setToolTip('手动选择后会固定该表情。选择「跟随对话」恢复自动变化。')
    display.addRow('表情',w.expressions)
    w.opacity_controls = {}
    for key, title, default in (('dialogue','对话与输入区背景不透明度',0),
                                ('history','历史背景不透明度',82)):
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(0,100)
        slider.setValue(w.settings.get('opacity',{}).get(key,default))
        row = QHBoxLayout()
        row.addWidget(slider,1)
        percent = QLabel(f'{slider.value()}%')
        row.addWidget(percent)
        slider.valueChanged.connect(lambda value, label=percent: label.setText(f'{value}%'))
        slider.valueChanged.connect(w.save_opacity)
        w.opacity_controls[key] = slider
        display.addRow(title,row)
    w.backgrounds.currentIndexChanged.connect(w.save_appearance)
    w.outfits.currentIndexChanged.connect(w.save_appearance)
    w.expressions.currentIndexChanged.connect(w.save_expression)
    w.portrait_enabled.toggled.connect(w.save_appearance)

    automatic = QCheckBox('自动领取每日来信')
    automatic.setChecked(w.settings.get('auto_letter',False))
    automatic.toggled.connect(w.set_auto_letter)
    data.addRow(automatic)
    w.birthday = QLineEdit(w.settings.get('birthday',''))
    w.birthday.setPlaceholderText('07-16')
    birthday_row = QHBoxLayout()
    birthday_row.addWidget(w.birthday,1)
    save_birthday = QPushButton('保存生日')
    save_birthday.clicked.connect(w.save_birthday)
    birthday_row.addWidget(save_birthday)
    data.addRow('生日（月-日）',birthday_row)
    w.update_panel = UpdatePanel(w)
    data.addRow('软件更新', w.update_panel)
    for content in (api_content,role_content,voice_content,display_content,data_content):
        content.addStretch()
    w.settings_status = QLabel()
    w.settings_status.setWordWrap(True)
    w.settings_status.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(w.settings_status)
    page_footer(w.settings_page, layout)
    w.settings_page.back_button.setIcon(icon('back', '#745437'))


def build_history(w):
    w.history_page = ScenePage(w)
    layout, heading = page_layout(w.history_page, 'Back Log', '对话回顾')
    layout.setContentsMargins(32, 28, 32, 24)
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
    scroll = w.history_scroll = QScrollArea()
    scroll.setObjectName('backlogScroll')
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
    scroll.viewport().setAutoFillBackground(False)
    container = QWidget()
    container.setObjectName('backlogContent')
    w.history_rows = QVBoxLayout(container)
    w.history_rows.setContentsMargins(12, 8, 16, 20)
    w.history_rows.setSpacing(26)
    w.history_rows.setAlignment(Qt.AlignmentFlag.AlignTop)
    scroll.setWidget(container)
    layout.addWidget(scroll, 1)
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
        line.setSpacing(14)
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
            line.addSpacing(58)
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
