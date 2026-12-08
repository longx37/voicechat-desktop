import json
from contextlib import ExitStack
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import wave

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QProcess
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import app
import core
from recordings import RecordingLibrary


class SpeechDeliveryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def test_reply_is_hidden_until_voice_and_failure_retries_same_reply(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            reference = data / 'happy.wav'
            reference.touch()
            roles = {'demo': {'name': '示例角色', 'style': '自然交流。'}}
            voices = [{'role': 'demo', 'name': '示例声音', 'adapter': 'model',
                       'reference': 'natural.wav', 'references': {'happy': str(reference)}}]
            reply = {'ja': 'よかった。', 'zh': '太好了。', 'model': 'fixture', 'voice_tone': 'happy'}
            with patch('core.DATA', data), patch('app.DATA', data), patch('auth.DATA', data), \
                 patch.dict(core.ROLES, roles, clear=True), patch('app.voice_catalog', return_value=voices), \
                 patch('chat.reply', return_value=reply) as request, ExitStack() as lifetime:
                window = app.Window()
                lifetime.callback(window.close)
                window.models.addItem('Fixture', 'fixture')
                window.input.setPlainText('今天有好消息')
                with patch.object(window.process, 'state', return_value=QProcess.ProcessState.Running), \
                     patch.object(window.process, 'write', side_effect=len) as write, \
                     patch.object(window, 'play') as play:
                    window.send_message()
                    deadline = time.monotonic() + 5
                    while not window.speech_job and time.monotonic() < deadline:
                        QTest.qWait(10)
                    self.assertIsNotNone(window.speech_job)
                    original_job = dict(window.speech_job)
                    self.assertEqual(json.loads(write.call_args.args[0])['reference'], str(reference))
                    self.assertEqual(window.status.text(), '等待回复…')
                    window.handle_speech_event({'type': 'progress', 'request_id': original_job['request_id'],
                                                'step': 12, 'total': 40})
                    self.assertIn('12 / 40', window.settings_status.text())
                    self.assertEqual(window.status.text(), '等待回复…')
                    self.assertIn('今天有好消息', window.transcript.toPlainText())
                    self.assertEqual(len(window.visible_messages()), 1)
                    window.handle_speech_event({'type': 'error', 'request_id': 'older', 'message': '迟到'})
                    self.assertEqual(len(window.visible_messages()), 1)
                    window.handle_speech_event({'type': 'error', 'request_id': original_job['request_id'],
                                                'message': '测试语音故障'})
                    row = window.visible_messages()[-1]
                    self.assertEqual(row['translation'], '太好了。')
                    self.assertIsNone(row['audio'])
                    self.assertEqual(row['voice_tone'], 'happy')
                    window.synthesize_history(row)
                    retry = dict(window.speech_job)
                    self.assertNotEqual(retry['request_id'], original_job['request_id'])
                    self.assertEqual(retry['message_id'], row['id'])
                    self.assertEqual(retry['reference'], str(reference))
                    with wave.open(retry['output'], 'wb') as recording:
                        recording.setparams((1, 2, 48000, 0, 'NONE', 'not compressed'))
                        recording.writeframes(bytes(96))
                    window.handle_speech_event({'type': 'done', 'request_id': retry['request_id'],
                                                'output': retry['output']})
                    self.assertEqual(window.visible_messages()[-1]['audio'], retry['output'])
                    self.assertIn('太好了', window.transcript.toPlainText())
                    self.assertFalse(window.busy)
                    request.assert_called_once()
                    play.assert_called_once_with(retry['output'])

    def test_saved_pending_reply_is_recoverable_and_unknown_tone_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'test.sqlite'
            history = core.History(path)
            history.add('demo', 'assistant', 'うん。', voice_tone=['unknown'], awaiting_voice=True)
            self.assertEqual(history.messages('demo')[0]['awaiting_voice'], 1)
            reopened = core.History(path)
            reopened.release_pending_voice()
            row = reopened.messages('demo')[0]
            self.assertEqual((row['awaiting_voice'], row['voice_tone']), (0, 'natural'))
            self.assertEqual(core.voice_reference({'reference': 'default.wav',
                                                   'references': {'happy': 'missing.wav'}}, 'happy'),
                             'default.wav')

    def test_reopen_reuses_complete_recording_and_deletion_keeps_dialogue(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            output = data / 'audio' / 'match.wav'
            output.parent.mkdir()
            job = {'request_id': 'match', 'text': 'うん。', 'character': 'default',
                   'adapter': 'adapter', 'reference': 'reference.wav', 'output': str(output),
                   'awaiting_reply': True, 'autoplay': False}
            history = core.History(data / 'history.sqlite3')
            history.add('default', 'assistant', job['text'], awaiting_voice=True, speech_job=job)
            with wave.open(str(output), 'wb') as recording:
                recording.setparams((1, 2, 48000, 0, 'NONE', 'not compressed'))
                recording.writeframes(bytes(960))
            with patch('core.DATA', data), patch('app.DATA', data), patch('auth.DATA', data), \
                 patch.dict(core.ROLES, {'default': {'name': '角色', 'style': '自然交流。'}}, clear=True), \
                 patch.object(app.QTimer, 'singleShot'), patch('chat.reply') as request:
                window = app.Window()
                try:
                    self.assertFalse(window.visible_messages())
                    with patch.object(window.process, 'start') as launch:
                        window.resume_saved_speech()
                    launch.assert_not_called()
                    request.assert_not_called()
                    self.assertIsNone(history.pending_speech_job())
                    self.assertEqual(window.visible_messages()[0]['audio'], str(output))
                    from ui import show_recordings
                    window.show()
                    show_recordings(window)
                    self.assertEqual(window.recording_list.count(), 1)
                    self.assertIn('0.01 秒', window.recording_list.item(0).text())
                    with patch.object(app.QMessageBox, 'question', return_value=app.QMessageBox.StandardButton.Yes):
                        window.delete_recording(str(output))
                    self.assertEqual(window.recording_list.count(), 0)
                    row = history.messages('default')[0]
                    self.assertEqual(row['text'], 'うん。')
                    self.assertIsNone(row['audio'])
                    self.assertFalse(output.exists())
                finally:
                    window.close()

    def test_interrupted_task_reuses_original_parameters(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            job = {'request_id': 'pending', 'text': 'うん。', 'character': 'default',
                   'adapter': 'original', 'reference': 'selected.wav',
                   'output': str(data / 'audio' / 'pending.wav'), 'awaiting_reply': True, 'autoplay': False}
            history = core.History(data / 'history.sqlite3')
            history.add('default', 'assistant', job['text'], awaiting_voice=True, speech_job=job)
            with patch('core.DATA', data), patch('app.DATA', data), patch('auth.DATA', data), \
                 patch.object(app.QTimer, 'singleShot'), patch('chat.reply') as request:
                window = app.Window()
                try:
                    with patch.object(window.process, 'state', return_value=QProcess.ProcessState.Running), \
                         patch.object(window.process, 'write', side_effect=len) as write:
                        window.resume_saved_speech()
                    self.assertEqual(json.loads(write.call_args.args[0]), job)
                    window.speech_exit()
                    self.assertEqual(history.pending_speech_job(), job)
                    window.discard_saved_speech()
                    self.assertIsNone(history.pending_speech_job())
                    request.assert_not_called()
                finally:
                    window.close()

    def test_backup_restore_includes_history_and_notes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            history = core.History(root / 'history.sqlite3')
            history.add('demo', 'user', '备份中的发言')
            history.save_notes('demo', '手动备注')
            history.export_backup(root / 'save.sqlite3')
            history.add('demo', 'user', '恢复前新增的话')
            history.restore_backup(root / 'save.sqlite3', root / 'rollback.sqlite3')
            self.assertEqual([row['text'] for row in history.messages('demo')], ['备份中的发言'])
            self.assertEqual(history.memory('demo')['notes'], '手动备注')
            self.assertEqual(len(core.History(root / 'rollback.sqlite3').messages('demo')), 2)

    def test_recording_deletion_refuses_paths_outside_library(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            outside = root / 'outside.wav'
            outside.touch()
            library = RecordingLibrary(root / 'audio', core.History(root / 'history.sqlite3'))
            with self.assertRaises(ValueError):
                library.delete(outside)
            self.assertTrue(outside.exists())

    def test_startup_keeps_saved_role_voice_and_subscription_model(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            roles = {'first': {'name': '角色甲'}, 'saved': {'name': '角色乙'}}
            voices = [{'role': 'first', 'name': '声音甲', 'adapter': 'other'},
                      {'role': 'saved', 'name': '声音乙', 'adapter': 'saved-adapter'}]
            config = {'role': 'saved', 'provider': 'chatgpt', 'chat_model': 'saved-model',
                      'voices': {'saved': 'saved-adapter'},
                      'reasoning_efforts': {'saved-model': 'high'}}
            core.atomic_json(data / 'settings.json', config)
            with patch('core.DATA', data), patch('app.DATA', data), patch('auth.DATA', data), \
                 patch.dict(core.ROLES, roles, clear=True), patch('app.voice_catalog', return_value=voices), \
                 patch('auth.Auth.account', return_value={'access_token':'fixture'}), \
                 patch.object(app.Window, 'load_models') as load_models:
                window = app.Window()
                try:
                    QTest.qWait(1)
                    load_models.assert_not_called()
                    self.assertEqual(window.character, 'saved')
                    self.assertEqual(window.voice_picker.count(), 1)
                    self.assertEqual(window.selected_voice()['adapter'], 'saved-adapter')
                    self.assertEqual(window.selected_model(), 'saved-model')
                    self.assertEqual(window.reasoning.currentData(), 'high')
                    window.models.blockSignals(True)
                    window.models.clear()
                    window.models.addItem('Model returned by refresh', 'different-model')
                    window.restore_model_selection('saved-model')
                    window.models.blockSignals(False)
                    self.assertEqual(window.selected_model(), 'saved-model')
                finally:
                    window.close()
                saved = core.load_settings()
                self.assertEqual(saved['reasoning_efforts']['saved-model'], 'high')
                self.assertEqual(saved['chat_model'], 'saved-model')

    def test_window_shutdown_saves_only_to_its_original_settings_file(self):
        with tempfile.TemporaryDirectory() as folder:
            original = Path(folder) / 'original'
            other = Path(folder) / 'other'
            core.atomic_json(other / 'settings.json', {'role': 'preserve-me'})
            before = (other / 'settings.json').read_bytes()
            with patch('core.DATA', original), patch('app.DATA', original), patch('auth.DATA', original):
                window = app.Window()
            with patch('core.DATA', other), patch('app.DATA', other):
                window.close()
                initial = (original / 'settings.json').read_bytes()
                window.settings['role'] = 'second-close'
                window.close()
            self.assertEqual((other / 'settings.json').read_bytes(), before)
            self.assertEqual((original / 'settings.json').read_bytes(), initial)
