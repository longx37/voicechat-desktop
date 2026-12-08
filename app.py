import html
import json
from datetime import date
from pathlib import Path
import sqlite3
import sys
import threading
import uuid
import wave

from PySide6.QtCore import QEvent, QLockFile, QProcess, QProcessEnvironment, QThread, QTimer, QUrl, Signal, Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMessageBox, QTextEdit

from auth import Auth, Cancelled
import chat
from providers import SERVICES, ServiceStore, model_info
from core import APP, DATA, ROLES, History, atomic_json, default_voice, load_settings, speech_runtime, voice_catalog, voice_reference
from persona import player_name, PACKS, stage_policy
from recordings import RecordingLibrary, duration
from appearance import Appearance
from profile_paths import FROZEN, USER_ASSETS, external_program, register_legacy_install, speech_python_launch
from stories import Stories, STAGES, next_stage


class Task(QThread):
    status = Signal(str)

    def __init__(self, action, kind, parent):
        super().__init__(parent)
        self.action, self.kind = action, kind
        self.cancel = threading.Event()
        self.result, self.error = None, None

    def run(self):
        try:
            self.result = self.action(self.cancel, self.status.emit)
        except Cancelled:
            self.error = '已取消。'
        except Exception as exc:
            # HTTP errors are rendered without request URLs or credentials.
            import httpx
            self.error = '网络连接失败或超时，请检查网络后重试。' if isinstance(exc, httpx.HTTPError) else str(exc)


class InputBox(QTextEdit):
    send = Signal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers():
            self.send.emit()
        else:
            super().keyPressEvent(event)


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('VoiceChat · 角色语音聊天')
        self.resize(1280, 720)
        self.settings_path = DATA / 'settings.json'
        self.settings = load_settings()
        self.restoring_settings = True
        self.history = History()
        pending_voice = self.history.pending_speech_job()
        if not pending_voice:
            self.history.release_pending_voice()
        self.recordings = RecordingLibrary(DATA / 'audio', self.history)
        self.stories = Stories(self.history)
        self.appearance = Appearance(USER_ASSETS, DATA / 'scene-catalog.json')
        self.story_topic = None
        self.letter_intro = None
        self.scene_only = False
        self.letter_attempts = set()
        self.letter_request = None
        self.letter_task = None
        self.letter_error = ''
        self.reply_story = None
        self.auth = Auth()
        self.services = ServiceStore(DATA)
        self.voices = voice_catalog()
        self.model_details = {}
        self.task = None
        self.busy = False
        self.closing = False
        self.shutdown_done = False
        self.speech_job = None
        self.speech_buffer = b''
        self.last_audio = None
        self._was_maximized = False
        self.audio_output = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio_output)
        self.player.errorOccurred.connect(lambda *_: self.set_status('音频播放失败：' + self.player.errorString()))
        self.process = QProcess(self)
        self.process.setWorkingDirectory(str(APP))
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert('PYTHONIOENCODING', 'utf-8')
        environment.insert('PYTHONUTF8', '1')
        if FROZEN:
            environment.insert('VOICECHAT_DATA_DIR', str(DATA))
        self.process.setProcessEnvironment(environment)
        self.process.readyReadStandardOutput.connect(self.read_speech)
        self.process.readyReadStandardError.connect(self.read_speech_log)
        self.process.finished.connect(self.speech_exit)
        self.process.errorOccurred.connect(self.speech_error)
        self.build_ui()
        self.refresh_accounts()
        self.change_role()
        self.change_provider()
        self.restoring_settings = False
        if pending_voice:
            QTimer.singleShot(0, self.resume_saved_speech)
        self.letter_timer = QTimer(self)
        self.letter_timer.timeout.connect(self.check_daily_letter)
        self.letter_timer.start(60_000)
        QTimer.singleShot(0, self.check_daily_letter)

    def build_ui(self):
        from ui import build_ui
        build_ui(self, InputBox)

    @property
    def character(self):
        return self.roles.currentData()

    def set_status(self, text):
        self.status.setText(text)
        self.settings_status.setText(text)

    def hide_scene_ui(self):
        if not self.play_view.isVisible() or self.letter_arrival.key:
            return False
        self.scene_only = True
        self.play_view.hide()
        self.centralWidget().setFocus()
        return True

    def scene_clicked(self, button):
        if self.scene_only and button == Qt.MouseButton.LeftButton:
            self.scene_only = False
            self.play_view.show()
            if not self.maybe_show_letter():
                self.centralWidget().setFocus()
        elif button == Qt.MouseButton.RightButton:
            self.hide_scene_ui()

    def keyPressEvent(self, event):
        if (event.key() == Qt.Key.Key_Space and not event.modifiers()
                and not event.isAutoRepeat() and self.hide_scene_ui()):
            event.accept()
        else:
            super().keyPressEvent(event)

    def selected_model(self):
        return self.models.currentText().strip() if self.models.isEditable() else self.models.currentData()

    def model_setting_key(self, model):
        return model if self.provider.currentData() == 'chatgpt' else self.provider.currentData() + ':' + model

    def service_config(self):
        provider = self.provider.currentData()
        return None if provider == 'chatgpt' else self.services.get(provider)

    def save_settings(self, *_):
        if self.restoring_settings:
            return
        voice = self.voice_picker.currentData()
        self.settings['role'] = self.character
        self.settings['autoplay'] = self.autoplay.isChecked()
        self.settings['fullscreen'] = self.fullscreen.isChecked()
        if voice and voice['role'] == self.character:
            self.settings.setdefault('voices', {})[self.character] = voice['adapter']
        model = self.selected_model()
        provider = self.provider.currentData()
        self.settings['provider'] = provider
        if model:
            if provider == 'chatgpt':
                self.settings['chat_model'] = model
            else:
                self.settings.setdefault('api_models', {})[provider] = model
            if provider != 'chatgpt' or model in self.model_details:
                self.settings.setdefault('reasoning_efforts', {})[self.model_setting_key(model)] = self.reasoning.currentData()
        atomic_json(self.settings_path, self.settings)

    def set_fullscreen(self, enabled):
        if enabled != self.isFullScreen():
            if enabled:
                self._was_maximized = self.isMaximized()
                self.showFullScreen()
            elif self._was_maximized:
                self.showMaximized()
            else:
                self.showNormal()
        self.fullscreen.blockSignals(True)
        self.fullscreen.setChecked(self.isFullScreen())
        self.fullscreen.blockSignals(False)
        self.save_settings()

    def toggle_fullscreen(self):
        self.set_fullscreen(not self.isFullScreen())

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, 'fullscreen'):
            if self.fullscreen.isChecked() != self.isFullScreen():
                self.fullscreen.blockSignals(True)
                self.fullscreen.setChecked(self.isFullScreen())
                self.fullscreen.blockSignals(False)
                self.save_settings()

    def change_model(self, *_):
        model = self.selected_model()
        provider = self.provider.currentData()
        details = self.model_details.get(model, {}) if provider == 'chatgpt' else model_info(provider, model or '')
        default = details.get('default_effort')
        default_name = chat.REASONING_LABELS.get(default)
        self.reasoning.blockSignals(True)
        self.reasoning.clear()
        self.reasoning.addItem(f'自动（模型默认：{default_name}）' if default_name else '自动（模型默认）', None)
        for level in details.get('efforts', []):
            effort = level['effort']
            self.reasoning.addItem(f'{chat.REASONING_LABELS[effort]} · {effort}', effort)
            self.reasoning.setItemData(self.reasoning.count()-1, level.get('description', ''), Qt.ItemDataRole.ToolTipRole)
        saved = self.settings.get('reasoning_efforts', {}).get(self.model_setting_key(model)) if model else None
        if provider == 'chatgpt' and model not in self.model_details and saved in chat.REASONING_LABELS:
            self.reasoning.addItem(f'{chat.REASONING_LABELS[saved]} · {saved}', saved)
        self.reasoning.setCurrentIndex(max(0, self.reasoning.findData(saved)))
        self.reasoning.blockSignals(False)
        self.reasoning.setEnabled(not self.busy and self.reasoning.count() > 1)
        self.reasoning.setToolTip('仅显示当前服务与模型支持的接口选项。' if details.get('efforts') else
                                 '模型未返回可用推理档位，使用模型默认设置。')
        self.save_settings()

    def set_busy(self, busy):
        self.busy = busy
        for widget in (self.provider, self.save_api, self.base_url, self.api_key,
                       self.roles, self.voice_picker, self.voice_refresh, self.accounts, self.login, self.logout,
                       self.refresh, self.models, self.send, self.clear, self.memory_notes, self.reset_memory):
            widget.setEnabled(not busy)
        self.cancel.setEnabled(busy)
        self.reasoning.setEnabled(not busy and self.reasoning.count() > 1)
        if self.history_page.isVisible():
            from ui import render_history
            render_history(self)
        self.refresh_recordings()
        if self.letter_page.isVisible():
            self.refresh_letter()
        if self.bond_page.isVisible():
            from ui import render_bond
            render_bond(self)

    def change_role(self, *_):
        self.player.stop()
        self.story_topic = None
        self.letter_intro = None
        self.letter_error = ''
        chosen = self.settings.get('voices', {}).get(self.character)
        self.populate_voices(chosen)
        self.render_history()
        self.refresh_memory_view()
        self.refresh_appearance_controls()
        self.save_settings()

    def refresh_voices(self, *_):
        if self.busy:
            return
        selected = self.voice_picker.currentData()
        chosen = selected['adapter'] if selected and selected['role'] == self.character else self.settings.get('voices', {}).get(self.character)
        self.voices = voice_catalog()
        self.populate_voices(chosen)
        self.save_settings()
        count = self.voice_picker.count()
        self.set_status(f'声音列表已刷新，{ROLES[self.character]["name"]}找到 {count} 个训练版本。')

    def populate_voices(self, chosen):
        voices = [voice for voice in self.voices if voice['role'] == self.character]
        preferred = next((voice for voice in voices if voice['adapter'] == chosen), None) or default_voice(voices, self.character)
        self.voice_picker.blockSignals(True)
        self.voice_picker.clear()
        for voice in voices:
            self.voice_picker.addItem(voice['name'], voice)
            self.voice_picker.setItemData(self.voice_picker.count()-1, voice['adapter'], Qt.ItemDataRole.ToolTipRole)
        self.voice_picker.setCurrentIndex(voices.index(preferred) if preferred else -1)
        self.voice_picker.blockSignals(False)

    def open_settings_page(self):
        self.refresh_voices()
        self.refresh_memory_view()
        self.settings_page.show_page()

    def refresh_memory_view(self):
        state = self.history.memory(self.character)
        self.memory_notes.blockSignals(True)
        self.memory_notes.setPlainText(state['notes'])
        self.memory_notes.blockSignals(False)
        facts = '\n'.join('• '+f['value'] for f in state['facts'])
        self.memory_info.setPlainText(('聊天摘要：'+state['summary'] if state['summary'] else '聊天摘要将在成功回复后逐步形成。')
                                      + ('\n\n已记住：\n'+facts if facts else ''))
        loaded = (PACKS/self.character/'persona.md').exists()
        stage = stage_policy(self.character).get('label', '自定义日常') if loaded else ''
        self.persona_info.setText(f'已加载角色资料 · {stage} · 对话对象 {player_name()}'
                                 if loaded else '当前角色使用基础人设。')

    def save_memory_notes(self):
        self.history.save_notes(self.character,self.memory_notes.toPlainText())

    def reset_character_memory(self):
        if not self.busy:
            self.history.clear_memory(self.character)
            self.refresh_memory_view()
            self.set_status('当前角色的自动记忆已清除，手动备注保留。')

    def render_history(self):
        self.render_scene_dialogue()
        if self.history_page.isVisible():
            from ui import render_history
            render_history(self)

    def render_scene_dialogue(self):
        rows = self.visible_messages()
        row = rows[-1] if rows else None
        letter_key = self.letter_arrival.key or self.letter_intro
        if letter_key and letter_key == (self.story_scope(), date.today().isoformat()) and (letter := self.today_letter()):
            row = {'role':'assistant', 'text':letter['ja'], 'translation':letter['zh']}
        self.dialogue_name.setText(player_name() if row and row['role'] == 'user' else ROLES[self.character]['name'])
        light_backdrop = self.opacity_controls['dialogue'].value() >= 60
        primary = '#34271e' if light_backdrop else '#fff9ee'
        secondary = '#624934' if light_backdrop else '#f1dcc1'
        if row:
            text = html.escape(row['text']).replace('\n', '<br>')
            translation = html.escape(row['translation']).replace('\n', '<br>')
            self.transcript.setHtml(f'<p style="font-size:19px;color:{primary}">{text}</p>' +
                (f'<p style="font-size:14px;color:{secondary}">{translation}</p>' if translation else ''))
        else:
            self.transcript.setHtml(f'<p style="font-size:17px;color:{secondary}">在下方输入中文，开始聊天。</p>')

    def visible_messages(self):
        return [row for row in self.history.messages(self.character) if not row['awaiting_voice']]

    def selected_voice(self):
        voice = self.voice_picker.currentData()
        return voice if voice and voice['role'] == self.character else None

    def synthesize_history(self, message):
        if self.busy:
            return
        voice = (next((v for v in self.voices if v['adapter'] == message['voice'] and v['role'] == self.character), None)
                 if message['voice'] else self.selected_voice())
        if voice:
            job = self.history.pending_speech_job()
            if job and job.get('message_id') != message['id']:
                self.set_status('请先在录音管理中恢复或放弃上一条语音任务。')
                return
            if job:
                self.resume_saved_speech()
                return
            job = self.speech_request(message['text'], voice, message['voice_tone'], autoplay=True)
            job['message_id'] = message['id']
            self.history.save_speech_job(job)
            self.start_speech(job)
        else:
            self.set_status('找不到这条回复绑定的声音，请检查角色的声音设置后重试。')

    def refresh_accounts(self):
        self.accounts.blockSignals(True)
        self.accounts.clear()
        for account in self.auth.accounts:
            self.accounts.addItem(account.get('email', 'ChatGPT') + ' · ' + account['client_id'][-6:], account['client_id'])
        self.accounts.addItem('添加 ChatGPT 账号', None)
        index = self.accounts.findData(self.auth.active)
        self.accounts.setCurrentIndex(index if index >= 0 else self.accounts.count()-1)
        self.accounts.blockSignals(False)

    def select_account(self, *_):
        self.auth.active = self.accounts.currentData()
        self.auth.save()
        self.change_provider()
        self.set_status('已选择账号，请读取聊天模型；未登录的账号请先登录。')

    def change_provider(self, *_):
        provider = self.provider.currentData()
        subscription = provider == 'chatgpt'
        self.player.stop()
        self.account_panel.setVisible(subscription)
        self.api_panel.setVisible(not subscription)
        self.models.blockSignals(True)
        self.models.clear()
        self.models.setEditable(not subscription)
        self.model_details = {}
        if subscription:
            self.restore_model_selection(self.settings.get('chat_model'))
        else:
            config = self.services.get(provider)
            self.base_url.setText(config['base_url'])
            self.api_key.setText(config['api_key'])
            options = SERVICES[provider]['models']
            for name in options:
                self.models.addItem(name, name)
                self.models.setItemData(self.models.count()-1, '预设模型 ID，尚未确认当前接口和账号可用。', Qt.ItemDataRole.ToolTipRole)
            saved = self.settings.get('api_models', {}).get(provider)
            self.restore_model_selection(saved)
        self.models.blockSignals(False)
        self.change_model()
        self.service_note.setText(
            'ChatGPT 订阅：使用官方登录。Plus 额度与其他使用订阅的应用共享。' if subscription else
            '文字、角色设定和最近对话将发送给当前 API 服务，费用由对应平台收取。密钥仅在本机加密保存。'
            + (' 千问建议复制控制台的 API Host，填写 https://实际域名/compatible-mode/v1；域名中的 WorkspaceId 必须替换为实际业务空间 ID，密钥须属于同一地域。' if provider == 'qwen' else '')
            + ' 模型列表不可用时，可以直接输入模型 ID。')
        authorized = bool(self.auth.account()) if subscription else bool(config['api_key'])
        if authorized and self.selected_model():
            self.set_status('已载入保存的聊天设置。')
        else:
            self.set_status('在右侧设置中登录并读取模型。' if subscription else '请在设置中保存 API 配置，再读取模型或手动填写模型 ID。')

    def restore_model_selection(self, saved):
        if not saved:
            return
        index = self.models.findData(saved)
        if index >= 0:
            self.models.setCurrentIndex(index)
        elif self.models.isEditable():
            self.models.setEditText(saved)
        else:
            self.models.addItem(saved, saved)
            self.models.setCurrentIndex(self.models.count() - 1)

    def save_api_config(self):
        try:
            self.services.set(self.provider.currentData(), self.base_url.text(), self.api_key.text())
            self.set_status('API 配置已加密保存。可读取模型测试连接，也可以手动填写模型 ID。')
        except ValueError as exc:
            self.set_status(str(exc))

    def run_task(self, action, kind):
        if self.busy:
            return
        if kind != 'reply':
            self.player.stop()
        self.set_busy(True)
        self.task = Task(action, kind, self)
        self.task.status.connect(self.set_status)
        self.task.finished.connect(self.task_done)
        self.task.start()

    def start_login(self):
        selected = self.auth.account()
        self.run_task(lambda c, s: self.auth.sign_in(c, s, selected), 'login')

    def load_models(self):
        self.set_status('正在读取聊天模型列表…')
        service = self.service_config()
        self.run_task(lambda c, s: chat.list_models(self.auth, c, service), 'models')

    def task_done(self):
        task = self.task
        self.task = None
        self.set_busy(False)
        if self.closing:
            task.deleteLater()
            self.close()
            return
        if task.error or task.cancel.is_set():
            self.set_status(task.error or '已取消。')
        elif task.kind == 'login':
            self.refresh_accounts()
            self.set_status('登录完成，正在读取可用模型…')
            self.load_models()
        elif task.kind == 'models':
            subscription = self.provider.currentData() == 'chatgpt'
            saved = self.settings.get('chat_model') if subscription else self.settings.get('api_models', {}).get(self.provider.currentData())
            self.model_details = {model['id']: model for model in task.result}
            self.models.blockSignals(True)
            self.models.clear()
            for model in task.result:
                self.models.addItem(model['name'] + ' · ' + model['id'] if subscription else model['id'], model['id'])
                if not subscription:
                    self.models.setItemData(self.models.count()-1, '接口返回的模型；实际调用仍受账号权限和额度限制。', Qt.ItemDataRole.ToolTipRole)
            if not subscription:
                for name in SERVICES[self.provider.currentData()]['models']:
                    if self.models.findData(name) < 0:
                        self.models.addItem(name, name)
                        self.models.setItemData(self.models.count()-1, '预设模型 ID：当前接口未列出，请确认接入地址与账号权限。', Qt.ItemDataRole.ToolTipRole)
            self.restore_model_selection(saved)
            self.models.blockSignals(False)
            self.change_model()
            self.set_status('连接成功，可以开始聊天。' if subscription else
                            f'已读取 {len(task.result)} 个模型；列表保留预设 ID，也可手动输入。读取成功不代表所有模型均可调用。')
        elif task.kind == 'logout':
            self.refresh_accounts()
            self.models.clear()
            self.set_status(task.result)
        elif task.kind == 'reply':
            result = task.result
            voice = self.selected_voice()
            tone = result.get('voice_tone', 'natural')
            await_voice = bool(voice and self.autoplay.isChecked())
            job = self.speech_request(result['ja'], voice, tone, autoplay=True, awaiting_reply=True) if await_voice else None
            story = self.reply_story
            self.reply_story = None
            self.history.add(self.character, 'assistant', result['ja'], result['zh'],
                                          voice=voice['adapter'] if voice else None, model=result['model'],
                                          context=result.get('context'), voice_tone=tone, awaiting_voice=await_voice,
                                          speech_job=job, story_update={**story, 'result': result} if story else None)
            if story:
                self.appearance.apply(self.character, story['turn']['text'], result)
                self.refresh_appearance()
            self.history.update_memory(self.character,result.get('memory'),self.history.messages(self.character)[-31:])
            self.refresh_memory_view()
            self.render_history()
            if self.bond_page.isVisible():
                from ui import render_bond
                render_bond(self)
            if job:
                self.start_speech(job)
            else:
                self.set_status('文字回复已保存。')
        task.deleteLater()
        self.maybe_show_letter()

    def send_message(self):
        if self.busy:
            return
        if self.history.pending_speech_job():
            self.set_status('有一条中断的语音任务。请在录音管理中恢复或放弃。')
            return
        text = self.input.toPlainText().strip()
        if not text:
            return
        if not self.selected_model():
            self.set_status('请在右侧设置中选择 AI 服务及聊天模型。输入内容已保留。')
            return
        service = self.service_config()
        if service is not None and not service.get('api_key'):
            self.set_status('请先在设置中保存此服务的 API Key。输入内容已保留。')
            return
        if len(text) > 4000:
            self.set_status('请将每条消息控制在4000字以内。')
            return
        self.history.add(self.character, 'user', text)
        self.letter_intro = None
        self.input.clear()
        self.render_history()
        self.generate_reply()

    def generate_reply(self):
        character, model = self.character, self.selected_model()
        effort = self.reasoning.currentData()
        service = self.service_config()
        rows = self.history.messages(character)
        self.set_status('等待回复…')
        memory = self.history.memory(character)
        day = date.today()
        scope = self.story_scope()
        letter = self.today_letter() if self.story_topic == (scope, day.isoformat(), 'letter') else None
        relationship = self.story_topic == (scope, day.isoformat(), 'bond')
        earlier = [row for row in rows[:-1] if row['id'] > memory.get('context_after_id',0)][-30:]
        self.reply_story = {'scope': scope, 'day': day, 'turn': rows[-1], 'earlier': earlier,
                            'letter': letter, 'relationship': relationship}
        extra = self.stories.context(scope, letter, relationship) + '\n' + self.appearance.context(character)
        self.run_task(lambda c, s: chat.reply(self.auth, character, rows, model, c, effort, service, memory,
                                              extra_instructions=extra), 'reply')

    def story_scope(self):
        return f"{self.character}:{stage_policy(self.character).get('id', 'default')}"

    def today_letter(self):
        return self.stories.letter(self.story_scope(), date.today().isoformat())

    def check_daily_letter(self):
        if self.closing or self.maybe_show_letter():
            return
        if self.settings.get('auto_letter') and not self.today_letter():
            self.request_letter(automatic=True)

    def maybe_show_letter(self):
        if (self.closing or self.busy or not self.play_view.isVisible()
                or self.letter_arrival.key or self.history.pending_speech_job()):
            return False
        letter = self.today_letter()
        if not letter or letter['opened']:
            return False
        self.letter_arrival.present((self.story_scope(), letter['day']))
        self.render_scene_dialogue()
        return True

    def accept_arriving_letter(self):
        key = self.letter_arrival.key
        if key != (self.story_scope(), date.today().isoformat()):
            self.letter_arrival.dismiss()
            self.render_scene_dialogue()
            self.check_daily_letter()
            return
        try:
            self.open_or_play_letter(autoplay=self.autoplay.isChecked())
        except sqlite3.Error as error:
            self.set_status(f'来信未能打开，可再试一次。{error}')
            return
        letter = self.today_letter()
        if letter and letter['opened']:
            self.letter_intro = key
            self.story_topic = (*key, 'letter')
            self.letter_arrival.dismiss()
            self.render_scene_dialogue()
            from ui import show_letter
            show_letter(self)

    def request_letter(self, *, automatic=False):
        if self.closing or self.busy or self.letter_task or self.today_letter():
            self.refresh_letter()
            return
        service = self.service_config()
        model = self.selected_model()
        if not model or (service is not None and not service.get('api_key')) or (service is None and not self.auth.account()):
            if not automatic:
                self.letter_error = '请先设置可用的聊天模型和授权。'
                self.refresh_letter()
            return
        day = date.today()
        scope = self.story_scope()
        key = (scope, day, self.provider.currentData(), model)
        if automatic and key in self.letter_attempts:
            return
        self.letter_attempts.add(key)
        self.letter_request = (scope, day.isoformat())
        history = [{'role':'user','text':'请写今天的来信。','translation':''}]
        character = self.character
        effort = self.reasoning.currentData()
        birthday = self.settings.get('birthday','')
        account_id = self.auth.active if service is None else None
        self.letter_error = ''

        def generate(cancel, report):
            prompt, episode = self.stories.letter_prompt(scope, day, birthday)
            prompt += f"\n当前应用关系阶段：{STAGES[self.stories.state(scope)['stage']]}。"
            reply = chat.reply(self.auth, character, history, model, cancel, effort, service,
                               extra_instructions=prompt, account_id=account_id)
            return episode, reply

        self.letter_task = Task(generate, 'letter', self)
        self.letter_task.finished.connect(self.finish_letter_task)
        self.letter_task.start()
        self.refresh_letter()

    def finish_letter_task(self):
        task, self.letter_task = self.letter_task, None
        scope, day = self.letter_request
        self.letter_request = None
        if not task.cancel.is_set():
            if task.error:
                self.letter_error = task.error
            else:
                try:
                    episode, result = task.result
                    self.stories.save_letter(scope, day, result, episode)
                except (ValueError, sqlite3.Error) as error:
                    self.letter_error = f'来信未保存。{error}'
        if scope != self.story_scope():
            self.letter_error = ''
        task.deleteLater()
        if self.closing:
            self.close()
            return
        self.refresh_letter()

    def refresh_letter(self):
        from ui import render_letter
        render_letter(self)
        self.maybe_show_letter()

    def open_or_play_letter(self, *, autoplay=True):
        letter = self.today_letter()
        if self.busy or not letter:
            return
        scope = self.story_scope()
        pending = self.history.pending_speech_job()
        if pending:
            if pending.get('letter_key') == [scope, letter['day']]:
                self.resume_saved_speech()
            else:
                self.letter_error = '请先在录音管理中处理上一条任务。'
                self.refresh_letter()
            return
        self.letter_error = ''
        if letter['audio'] and Path(letter['audio']).is_file():
            self.play(letter['audio'])
        elif voice := self.selected_voice():
            job = self.speech_request(letter['ja'], voice, 'natural', autoplay=autoplay)
            job['letter_key'] = [scope, letter['day']]
            self.stories.open_letter(scope, letter['day'], job)
            self.start_speech(job)
        else:
            self.stories.open_letter(scope, letter['day'])
        self.refresh_letter()

    def choose_story_topic(self, kind):
        self.story_topic = (self.story_scope(), date.today().isoformat(), kind)
        page = self.letter_page if kind == 'letter' else self.bond_page
        page.close_page()
        self.set_status('现在可以聊今日来信。' if kind == 'letter' else '现在可以聊你们的相处关系。')

    def advance_bond(self):
        if not self.busy and self.stories.advance(self.story_scope()):
            self.story_topic = None
            self.set_status('关系阶段已更新。')
        from ui import render_bond
        render_bond(self)

    def adjust_bond(self, key, value):
        if not self.busy:
            self.stories.preference(self.story_scope(), key, value)
            from ui import render_bond
            render_bond(self)

    def save_birthday(self):
        value = self.birthday.text().strip()
        try:
            if value:
                value = date.fromisoformat('2000-' + value).strftime('%m-%d')
        except ValueError:
            self.set_status('请输入月-日，例如 07-16。')
            return
        self.settings['birthday'] = value
        self.save_settings()
        self.set_status('生日设置已保存。' if value else '生日设置已清除。')

    def speech_request(self, text, voice, tone, *, autoplay=False, awaiting_reply=False):
        request_id = uuid.uuid4().hex
        output = DATA / 'audio' / (request_id + '.wav')
        return {
            'request_id': request_id, 'text': text, 'adapter': voice['adapter'],
            'reference': voice_reference(voice, tone), 'output': str(output),
            'awaiting_reply': awaiting_reply, 'character': self.character,
            'autoplay': autoplay and self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState,
        }

    def resume_saved_speech(self):
        if self.busy or self.closing:
            return
        job = self.history.pending_speech_job()
        if job:
            job['autoplay'] = job['autoplay'] and job['character'] == self.character
            self.start_speech(job)

    def start_speech(self, job):
        self.speech_job = job
        self.set_busy(True)
        self.set_status('等待回复…' if job['awaiting_reply'] else '正在生成语音…')
        self.settings_status.setText('正在准备语音…')
        if 'letter_key' in job:
            self.refresh_letter()
        try:
            output = Path(job['output'])
            output.parent.mkdir(parents=True, exist_ok=True)
            if output.is_file():
                self.handle_speech_event({'request_id': job['request_id'], 'type': 'done', 'output': str(output)})
                return
            if self.process.state() == QProcess.ProcessState.NotRunning:
                self.speech_buffer = b''
                runtime = speech_runtime()
                python = runtime.get('python', runtime['repo'] / '.venv/Scripts/python.exe')
                program, variables = speech_python_launch(python)
                environment = self.process.processEnvironment()
                environment.remove('__PYVENV_LAUNCHER__')
                for key, value in variables.items():
                    environment.insert(key, value)
                self.process.setProcessEnvironment(environment)
                with external_program():
                    self.process.start(str(program), ['-u', str(APP / 'tts_worker.py')])
                    if not self.process.waitForStarted(3000):
                        raise OSError('语音后台启动失败，请检查 TTS 环境。')
            if not self.speech_job:
                return
            payload = (json.dumps(self.speech_job, ensure_ascii=False) + '\n').encode('utf-8')
            if self.process.write(payload) != len(payload):
                self.process.kill()
                raise OSError('无法提交语音任务。')
        except (OSError, ValueError) as error:
            self.finish_speech_failure(f'{error} 可在录音管理中恢复。', keep=True)

    def read_speech_log(self):
        data = bytes(self.process.readAllStandardError())
        with (DATA / 'tts.log').open('ab') as file:
            file.write(data)

    def read_speech(self):
        self.speech_buffer += bytes(self.process.readAllStandardOutput())
        while b'\n' in self.speech_buffer:
            line, self.speech_buffer = self.speech_buffer.split(b'\n', 1)
            try:
                event = json.loads(line)
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            if isinstance(event, dict):
                self.handle_speech_event(event)

    def handle_speech_event(self, event):
        job = self.speech_job
        if not job or event.get('request_id') != job['request_id']:
            return
        if event.get('type') == 'status':
            self.settings_status.setText(event['message'])
            if not job['awaiting_reply']:
                self.status.setText('正在生成语音…')
        elif event.get('type') == 'progress':
            step, total = event.get('step'), event.get('total')
            if type(step) is int and type(total) is int and 0 < step <= total:
                self.settings_status.setText(f'语音采样  {step} / {total}' if step < total else
                                             f'语音采样  {step} / {total} · 正在完成音频…')
        elif event.get('type') == 'error':
            self.finish_speech_failure('语音合成失败，可在历史记录中重试。' + event['message'])
        elif event.get('type') == 'done':
            try:
                if event.get('output') != job['output']:
                    raise OSError('语音文件无效。')
                seconds = duration(job['output'])
            except (OSError, EOFError, ValueError, wave.Error):
                self.finish_speech_failure('语音文件不完整，可在历史记录中重试。')
                return
            try:
                self.history.finish_speech_job(job, completed=True)
            except sqlite3.Error:
                self.finish_speech_failure('录音已生成，可在录音管理中恢复关联。', keep=True)
                return
            self.speech_job = None
            self.render_history()
            self.set_busy(False)
            self.last_audio = job['output']
            self.set_status('语音已生成，可在历史记录中重播。')
            elapsed = event.get('inference')
            detail = f'录音时长 {seconds:.2f} 秒'
            if isinstance(elapsed, (float, int)):
                detail += f' · 合成耗时 {elapsed:.1f} 秒'
            self.settings_status.setText(f'语音已生成 · {detail}')
            if 'letter_key' in job:
                self.refresh_letter()
            if job['autoplay']:
                self.play(job['output'])
            self.maybe_show_letter()

    def finish_speech_failure(self, status, *, keep=False):
        job, self.speech_job = self.speech_job, None
        if job:
            try:
                self.history.finish_speech_job(job, keep=keep)
                self.render_history()
            except sqlite3.Error:
                status = '暂时无法更新录音状态。重新打开应用后可恢复任务。'
        self.set_busy(False)
        self.set_status(status)
        if job and 'letter_key' in job:
            self.letter_error = status
            self.refresh_letter()

    def refresh_appearance_controls(self):
        for picker, key, automatic, options in (
            (self.outfits, 'outfits', '按场景自动选择', self.appearance.options(self.character)),
            (self.expressions, 'expressions', '跟随对话', self.appearance.expression_options(self.character)),
        ):
            picker.blockSignals(True)
            picker.clear()
            picker.addItem(automatic, '')
            for value, label in options.items():
                picker.addItem(label, value)
            choice = self.settings.get(key, {}).get(self.character, '')
            picker.setCurrentIndex(max(0,picker.findData(choice)))
            picker.setEnabled(bool(options))
            picker.blockSignals(False)
        self.refresh_appearance()

    def save_appearance(self, *_):
        self.settings['portrait'] = self.portrait_enabled.isChecked()
        self.settings['background'] = self.backgrounds.currentData()
        self.settings.setdefault('outfits',{})[self.character] = self.outfits.currentData()
        self.appearance.visual.pop(self.character,None)
        self.save_settings()
        self.refresh_appearance()

    def save_expression(self, *_):
        self.settings.setdefault('expressions', {})[self.character] = self.expressions.currentData()
        self.save_settings()
        self.refresh_appearance()

    def refresh_appearance(self):
        background = self.backgrounds.currentData() or self.appearance.background
        portrait = (self.appearance.portrait(self.character, self.outfits.currentData(), self.expressions.currentData())
                    if self.portrait_enabled.isChecked() else None)
        self.centralWidget().set_art(background, portrait)
        opacity = self.opacity_controls['dialogue'].value()
        alpha = round(opacity * 255 / 100)
        backdrop_style = ('#chatBackdrop { border:0; background:qlineargradient('
                          'x1:0,y1:0,x2:0,y2:1,stop:0 rgba(255,252,247,0),'
                          f'stop:0.10 rgba(255,252,247,{round(alpha * .72)}),'
                          f'stop:0.24 rgba(255,252,247,{alpha}),stop:1 rgba(255,252,247,{alpha})); }}')
        if opacity >= 60:
            backdrop_style += (' QLabel#speaker { color:#634833; }'
                               ' QTextEdit#messageInput { color:#34271e; placeholder-text-color:#624934; }'
                               ' QLabel#status { color:#826449; }')
        self.chat_backdrop.setStyleSheet(backdrop_style)
        for text_widget in (self.dialogue_name, self.transcript, self.input.viewport(), self.status):
            text_widget.graphicsEffect().setEnabled(opacity < 60)
        history_alpha = round(self.opacity_controls['history'].value() * 255 / 100)
        self.history_page.setStyleSheet(f'#{self.history_page.objectName()} {{ background:rgba(25,21,21,{history_alpha}); }}')

    def save_opacity(self, *_):
        self.settings['opacity'] = {key: slider.value() for key, slider in self.opacity_controls.items()}
        self.save_settings()
        self.refresh_appearance()
        self.render_scene_dialogue()

    def set_auto_letter(self, enabled):
        self.settings['auto_letter'] = enabled
        self.save_settings()
        if enabled:
            self.check_daily_letter()

    def speech_exit(self, *_):
        if self.speech_job:
            self.finish_speech_failure('语音后台意外退出，可在录音管理中恢复。', keep=True)

    def speech_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.speech_exit()

    def cancel_work(self):
        self.player.stop()
        if self.task:
            self.task.cancel.set()
            self.set_status('正在取消，请稍候…')
        elif self.speech_job:
            self.finish_speech_failure('已取消语音生成，可在历史记录中重试。')
            self.process.kill()
            self.process.waitForFinished(2000)

    def play(self, path):
        if self.speech_job:
            self.speech_job['autoplay'] = False
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.player.play()

    def stop_playback(self):
        if self.speech_job:
            self.speech_job['autoplay'] = False
        self.player.stop()

    def refresh_recordings(self):
        if self.recordings_page.isVisible():
            from ui import render_recordings
            render_recordings(self)

    def discard_saved_speech(self):
        if self.busy:
            return
        job = self.history.pending_speech_job()
        if job:
            self.history.finish_speech_job(job)
            self.render_history()
            self.refresh_recordings()
            self.recording_status.setText('已放弃语音任务，聊天文字已保留。')

    def delete_recording(self, path):
        if not path:
            return
        if QMessageBox.question(self, '删除录音', '删除选中的本机录音？聊天文字会保留。') != QMessageBox.StandardButton.Yes:
            return
        if self.player.source().toLocalFile() == path:
            self.stop_playback()
            self.player.setSource(QUrl())
        try:
            self.recordings.delete(path)
        except (OSError, ValueError, sqlite3.Error) as error:
            self.recording_status.setText(f'删除录音失败。{error}')
            return
        if self.last_audio == path:
            self.last_audio = None
        self.render_history()
        self.refresh_recordings()
        self.recording_status.setText('已删除录音。')

    def export_chat_backup(self):
        path, _ = QFileDialog.getSaveFileName(self, '备份聊天记录', 'VoiceChat-backup.sqlite3', 'SQLite 备份 (*.sqlite3)')
        if not path:
            return
        try:
            self.history.export_backup(path)
        except (OSError, ValueError, sqlite3.Error) as error:
            self.set_status(f'聊天备份失败。{error}')
            return
        self.set_status('聊天数据库已备份。音频文件保存在本机录音目录。')

    def restore_chat_backup(self):
        if self.busy or self.history.pending_speech_job():
            self.set_status('请先结束当前任务，再恢复聊天备份。')
            return
        path, _ = QFileDialog.getOpenFileName(self, '恢复聊天记录', '', 'SQLite 备份 (*.sqlite3)')
        if not path or QMessageBox.question(self, '恢复聊天记录', '用备份替换全部本地聊天和记忆？恢复前会自动保存一份备份。') != QMessageBox.StandardButton.Yes:
            return
        rollback = DATA / 'backups' / f'before-restore-{uuid.uuid4().hex[:12]}.sqlite3'
        try:
            rollback.parent.mkdir(parents=True, exist_ok=True)
            self.history.restore_backup(path, rollback)
        except (OSError, ValueError, sqlite3.Error) as error:
            self.set_status(f'恢复失败。{error}')
            return
        self.render_history()
        self.refresh_memory_view()
        self.set_status(f'聊天已恢复。恢复前的备份位于 {rollback}。')

    def clear_history(self):
        self.clear_confirmation.show()

    def confirm_clear_history(self):
        job = self.history.pending_speech_job()
        if self.busy or (job and job['character'] == self.character):
            self.set_status('请先在录音管理中恢复或放弃语音任务。')
            return
        self.player.stop()
        self.history.clear(self.character)
        self.refresh_memory_view()
        self.clear_confirmation.hide()
        self.render_history()

    def closeEvent(self, event):
        if self.shutdown_done:
            event.accept()
            return
        self.closing = True
        self.player.stop()
        running = [task for task in (self.task, self.letter_task) if task and task.isRunning()]
        update_task = self.update_panel.task
        if update_task and update_task.isRunning():
            running.append(update_task)
        if running:
            for task in running:
                task.cancel.set()
            self.set_status('正在结束后台任务，完成后关闭窗口…')
            event.ignore()
            return
        self.speech_job = None
        self.process.kill()
        self.process.waitForFinished(2000)
        self.save_settings()
        self.shutdown_done = True
        event.accept()


def apply_style(application):
    application.setStyleSheet('''
        QWidget { color:#dedbd4; font-size:13px; }
        QMainWindow, QWidget#stage { background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #171d2a,stop:1 #0d111b); }
        QDialog { background:#1a202d; }
        QWidget#emptyScene { background:transparent; }
        QLabel#brand { color:#fff0d9; font-size:11px; letter-spacing:2px; background:transparent; }
        QFrame#dialogue { background:transparent; border:0; }
        QLabel#speaker { color:#ffdeb1; font-size:16px; font-weight:600; background:transparent; }
        QTextBrowser#dialogueText { background:transparent; border:0; padding:0; }
        QFrame#inputSeparator { background:rgba(231,202,165,115); border:0; }
        QTextEdit#messageInput { background:transparent; color:#fff9ee; placeholder-text-color:#eed7bb;
            border:0; padding:5px 9px;
            selection-background-color:#d8bb96; selection-color:#453323; }
        QLabel#status { color:#c6a586; background:transparent; font-size:11px; }
        QTextBrowser, QTextEdit, QComboBox, QLineEdit { background:#242d3c; border:1px solid #3c4558;
            border-radius:5px; padding:6px; selection-background-color:#5c5872; }
        QToolButton { background:#202634; border:1px solid #3b3e4b; border-radius:12px; }
        QToolButton:hover { background:#363845; border-color:#aa9672; }
        QToolButton:disabled { background:#151b26; border-color:#262c38; }
        QToolButton#gameControl { background:rgba(236,206,162,202); border:1px solid rgba(121,92,62,145); border-radius:4px; }
        QToolButton#gameControl:hover { background:rgba(255,230,183,230); border-color:rgba(166,123,74,190); }
        QToolButton#gameControl:disabled { background:rgba(184,170,145,120); border-color:rgba(121,92,62,90); }
        QPushButton { background:#30394b; border:1px solid #4b5365; border-radius:5px; padding:8px 10px; min-height:18px; }
        QPushButton:hover { background:#42485b; } QPushButton:disabled { color:#64748b; background:#202c40; }
        QCheckBox { spacing:6px; }
        QWidget#sceneOverlay { background:rgba(18,22,28,155); }
        QWidget#storyOverlay, QWidget#storyContent { background:#fff9ef; }
        QScrollArea#storyScroll { background:#fff9ef; border:0; }
        QWidget#storyOverlay QLabel { color:#251d17; font-size:14px; }
        QWidget#storyOverlay QLabel#storyHeading { font-size:22px; font-weight:500; }
        QWidget#storyOverlay QLabel#storyTitle { font-size:16px; font-weight:600; }
        QWidget#storyOverlay QLabel#storySmall { font-size:12px; }
        QWidget#storyOverlay QLabel#letterTranslation { color:#766356; }
        QToolButton#storyBack { background:#ebd8bc; color:#513e2e; border:0; border-radius:8px; font-size:22px; }
        QToolButton#storyBack:hover { background:#e3cbaa; }
        QWidget#storyOverlay QPushButton { background:transparent; color:#78573d; border:1px solid #b29d85;
            border-radius:18px; min-height:34px; padding:0 16px; font-size:14px; }
        QWidget#storyOverlay QPushButton[storyAction="filled"] { background:#78573d; color:#fff9ef; border-color:#78573d; }
        QWidget#storyOverlay QPushButton[storyAction="text"] { border-color:transparent; }
        QWidget#storyOverlay QPushButton:hover { background:#f0e4d3; }
        QWidget#storyOverlay QPushButton[storyAction="filled"]:hover { background:#88674e; }
        QWidget#storyOverlay QPushButton:disabled { color:#a18c75; border-color:#e2d5c5; }
        QWidget#storyOverlay QPushButton[storyAction="filled"]:disabled { background:#ebded0; color:#9b8878; }
        QWidget#storyOverlay QProgressBar { background:#ebd8bc; border:0; border-radius:2px; }
        QWidget#storyOverlay QProgressBar::chunk { background:#78573d; border-radius:2px; }
        QLabel#pageTitle { font-family:Georgia; font-size:34px; font-style:italic; color:#e3d2ad; }
        QLabel#pageSubtitle, QLabel#pageRole { color:#a9a5a0; font-size:12px; }
        QScrollArea#backlogScroll, QScrollArea#settingsScroll, QWidget#backlogContent,
        QWidget#settingsContent, QFrame#backlogEntry { background:transparent; border:0; }
        QToolButton#backlogVoice { background:rgba(203,178,128,25); border:1px solid #8e7958; border-radius:22px; }
        QToolButton#backlogVoice:hover { background:rgba(203,178,128,65); }
        QToolButton#pageBack { border-color:#9e8561; border-radius:5px; background:#403a32; }
        QScrollBar:vertical { width:10px; background:rgba(190,166,122,30); margin:0; border:0; }
        QScrollBar::handle:vertical { background:#b9a17a; border-radius:5px; min-height:35px; }
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background:transparent; }
        QWidget#settingsOverlay { background:rgba(252,243,225,225); }
        QWidget#settingsOverlay QWidget { color:#66513f; }
        QWidget#settingsOverlay QTabWidget::pane { border:1px solid #bca685; background:#faf2e4; }
        QWidget#settingsOverlay QTabBar::tab {
            background:#ede1cd; border:1px solid #bca685; padding:8px 14px; margin-right:3px;
        }
        QWidget#settingsOverlay QTabBar::tab:selected { background:#faf2e4; border-bottom-color:#faf2e4; }
        QWidget#settingsOverlay QSlider::groove:horizontal { height:4px; background:#ded0b8; }
        QWidget#settingsOverlay QSlider::sub-page:horizontal { background:#a77f50; }
        QWidget#settingsOverlay QSlider::handle:horizontal {
            width:14px; margin:-5px 0; background:#fff7e9; border:1px solid #a77f50; border-radius:4px;
        }
        QWidget#settingsOverlay QLabel#pageTitle { color:#85613c; }
        QWidget#settingsOverlay QLabel#pageSubtitle { color:#927a60; }
        QWidget#settingsOverlay QComboBox, QWidget#settingsOverlay QLineEdit,
        QWidget#settingsOverlay QTextEdit, QWidget#settingsOverlay QTextBrowser {
            background:rgba(255,250,239,240); color:#594635; border:1px solid #c8b18f;
            selection-background-color:#ddc3a0; selection-color:#4b3727; }
        QWidget#settingsOverlay QComboBox:hover, QWidget#settingsOverlay QLineEdit:focus {
            border-color:#a98759; }
        QWidget#settingsOverlay QComboBox:disabled, QWidget#settingsOverlay QLineEdit:disabled {
            background:rgba(238,227,208,220); color:#aa9680; border-color:#d6c7b0; }
        QWidget#settingsOverlay QComboBox QAbstractItemView {
            background:#fff8e9; color:#594635; border:1px solid #bea27c;
            selection-background-color:#e4cbab; selection-color:#4b3727; outline:0; }
        QWidget#settingsOverlay QPushButton {
            background:#e9d4b4; color:#644b32; border:1px solid #bea17a; }
        QWidget#settingsOverlay QPushButton:hover { background:#f4e2c6; border-color:#a98759; }
        QWidget#settingsOverlay QPushButton:pressed { background:#dbc09a; }
        QWidget#settingsOverlay QPushButton:disabled {
            background:#ecdfcb; color:#ad9981; border-color:#d7c6ad; }
        QWidget#settingsOverlay QCheckBox::indicator {
            width:18px; height:18px; border:1px solid #bea17a; border-radius:3px; background:#fff9ed; }
        QWidget#settingsOverlay QCheckBox::indicator:checked {
            background:#e4c69c; border-color:#a98759; image:url('__CHECK_ICON__'); }
        QWidget#settingsOverlay QToolButton#pageBack {
            background:#ead5b6; border-color:#b7976e; }
        QWidget#settingsOverlay QToolButton#pageBack:hover { background:#f7e6cd; }
    '''.replace('__CHECK_ICON__', (APP / 'assets/check.svg').as_posix()))


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('VoiceChat.Desktop')
    application = QApplication(sys.argv)
    application.setApplicationName('VoiceChat')
    launcher_icon = DATA / 'assets' / 'launcher.ico'
    application.setWindowIcon(QIcon(str(launcher_icon if launcher_icon.is_file() else APP / 'assets' / 'voicechat.ico')))
    application.setFont(QFont('Microsoft YaHei UI', 10))
    # Prevent two GUI instances from racing rotating OAuth refresh tokens.
    lock = QLockFile(str(DATA / 'application.lock'))
    if not lock.tryLock(100):
        QMessageBox.information(None, 'VoiceChat', 'VoiceChat 已经运行，请切换到已有窗口。')
        return 0
    if not FROZEN:
        try:
            register_legacy_install(APP)
        except OSError:
            pass
    apply_style(application)
    try:
        window = Window()
    except Exception as exc:
        QMessageBox.critical(None, '启动失败', str(exc))
        return 1
    if window.fullscreen.isChecked():
        window.set_fullscreen(True)
    else:
        window.show()
    window.centralWidget().setFocus()
    return application.exec()


if __name__ == '__main__':
    sys.exit(main())
