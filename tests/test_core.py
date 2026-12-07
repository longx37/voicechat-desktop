import json
import sqlite3
from contextlib import closing
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import History, parse_reply, voice_catalog, default_voice
from chat import read_events
from auth import Cancelled


def events(*payloads):
    return [line for payload in payloads for line in ('data: ' + json.dumps(payload), '')]


class HistoryTest(unittest.TestCase):
    def test_legacy_history_preserves_rows_notes_and_audio_on_migration(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'legacy.db'
            with closing(sqlite3.connect(path)) as db:
                db.executescript("""
                    CREATE TABLE messages (id INTEGER PRIMARY KEY, character TEXT, role TEXT,
                        text TEXT, translation TEXT, audio TEXT, voice TEXT, model TEXT, created TEXT);
                    CREATE TABLE conversation_state (character TEXT PRIMARY KEY, summary TEXT,
                        through_id INTEGER, notes TEXT);
                    INSERT INTO messages VALUES (7,'demo','assistant','こんにちは。','你好。',
                        'old.wav','old-voice','old-model','2026-01-01 00:00:00');
                    INSERT INTO conversation_state VALUES ('demo','summary',7,'notes');
                """)
            history = History(path)
            row = history.messages('demo')[0]
            self.assertEqual((row['id'], row['audio'], row['voice'], row['context_json']),
                             (7, 'old.wav', 'old-voice', ''))
            memory = history.memory('demo')
            self.assertEqual((memory['summary'], memory['notes'], memory['context_after_id']),
                             ('summary', 'notes', 0))

    def test_role_isolation_restart_audio_and_clear(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'history.db'
            history = History(path)
            history.add('demo', 'user', '你好')
            row = history.add('demo', 'assistant', 'こんにちは。', '你好。', voice='first', model='chosen')
            history.add('another', 'user', '另一段对话')
            history.attach_audio(row, 'test.wav', 'second')
            restored = History(path)
            self.assertEqual(len(restored.messages('demo')), 2)
            self.assertEqual(restored.messages('demo')[1]['audio'], 'test.wav')
            self.assertEqual(restored.messages('demo')[1]['voice'], 'second')
            restored.clear('demo')
            self.assertEqual(restored.messages('demo'), [])
            self.assertEqual(restored.messages('another')[0]['text'], '另一段对话')


class VoiceCatalogueTest(unittest.TestCase):
    def test_example_reference_complete_checkpoints_and_lowest_loss(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            reference = root/'Example/audio/reference.ogg'
            reference.parent.mkdir(parents=True)
            reference.touch()
            output = root/'Example/outputs/example_lora'
            for name in ('checkpoint_best_val_loss_0000800_0.82', 'checkpoint_best_val_loss_0001000_0.81',
                         'checkpoint_final', 'checkpoint_0002000'):
                adapter = output/name
                adapter.mkdir(parents=True)
                (adapter/'adapter_config.json').write_text('{}')
                if name != 'checkpoint_0002000':
                    (adapter/'adapter_model.safetensors').touch()
            role = {'name': '示例', 'folder': 'Example', 'run': 'example_lora',
                    'reference': 'reference.ogg', 'reference_dir': 'audio'}
            with patch('core.ROOT', root), patch.dict('core.ROLES', {'example': role}, clear=True):
                voices = voice_catalog()
                self.assertEqual(len(voices), 3)
                self.assertTrue(all(v['role'] == 'example' and Path(v['reference']) == reference for v in voices))
                self.assertIn('0001000', default_voice(voices,'example')['adapter'])
                reference.unlink()
                self.assertEqual(voice_catalog(), [])


class ResponseTest(unittest.TestCase):
    def test_stream_requires_terminal_success(self):
        for tail in ([], events({'type': 'response.failed', 'response': {'error': {'code': 'subscription_sharing_usage_limit_exceeded'}}}),
                     events({'type': 'response.incomplete'})):
            with self.assertRaises(RuntimeError):
                read_events(events({'type': 'response.output_text.delta', 'delta': 'partial'}) + tail, threading.Event())

    def test_complete_stream_and_bilingual_validation(self):
        lines = events({'type': 'response.output_text.delta', 'delta': '{"ja":"こんにちは。",'},
                       {'type': 'response.output_text.delta', 'delta': '"zh":"你好。"}'},
                       {'type': 'response.completed', 'response': {'model': 'returned-model'}})
        text, model = read_events(lines, threading.Event())
        self.assertEqual(parse_reply(text), {'ja': 'こんにちは。', 'zh': '你好。'})
        self.assertEqual(model, 'returned-model')
        for bad in ('not json', '{"ja":"こんにちは"}', '[]', '{"ja":12,"zh":"你好"}'):
            with self.assertRaises(ValueError):
                parse_reply(bad)

    def test_cancel_rejects_partial_response(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(Cancelled):
            read_events(events({'type': 'response.completed'}), cancel)


if __name__ == '__main__':
    unittest.main()
