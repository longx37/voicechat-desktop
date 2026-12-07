import json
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
                 patch('chat.reply', return_value=reply) as request:
                window = app.Window()
                self.addCleanup(window.close)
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
                window.close()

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
