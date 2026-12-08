import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import httpx

from core import History
from profile_paths import import_legacy_profile
from updates import check_for_update, download_update


class InstallationTest(unittest.TestCase):
    def test_import_keeps_accounts_settings_history_and_voice_paths(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'legacy'
            legacy = source / 'data'
            (legacy / 'audio').mkdir(parents=True)
            audio = legacy / 'audio' / 'voice.wav'
            audio.write_bytes(b'fixture recording')
            (legacy / 'accounts.bin').write_bytes(b'fixture encrypted bytes')
            settings = {'provider':'qwen', 'api_models':{'qwen':'fixture'}}
            (legacy / 'settings.json').write_text(json.dumps(settings), encoding='utf-8')
            (legacy / 'speech-runtime.json').write_text('{"repo":"Irodori-TTS"}', encoding='utf-8')
            history = History(legacy / 'history.sqlite3')
            history.add('fixture','assistant','hello',audio=str(audio))
            history.save_speech_job({'output':str(legacy / 'audio' / 'pending.wav')})
            destination = root / 'profile' / 'data'

            self.assertTrue(import_legacy_profile(source, destination))
            self.assertFalse(import_legacy_profile(source, destination))
            self.assertEqual(json.loads((destination / 'settings.json').read_text()), settings)
            self.assertEqual((destination / 'accounts.bin').read_bytes(), b'fixture encrypted bytes')
            self.assertEqual(json.loads((destination / 'speech-runtime.json').read_text())['repo'],
                             str(root / 'Irodori-TTS'))
            migrated = History(destination / 'history.sqlite3')
            self.assertEqual(migrated.messages('fixture')[0]['audio'], str(destination / 'audio' / audio.name))
            self.assertEqual(migrated.pending_speech_job()['output'], str(destination / 'audio' / 'pending.wav'))
            self.assertEqual(history.messages('fixture')[0]['audio'], str(audio))

    def test_update_verifies_size_and_sha256_and_allows_retry(self):
        actual = b'MZfixture installer'
        manifest = {'schema':1, 'version':'1.10.0', 'url':'https://example.test/setup.exe',
                    'size':len(actual), 'sha256':sha256(actual).hexdigest(), 'notes':'Example'}
        submitted = actual[:-1] + b'!'

        def serve(request):
            return (httpx.Response(200, json=manifest) if request.url.path == '/manifest' else
                    httpx.Response(200, content=submitted))

        with TemporaryDirectory() as folder, patch('updates.client_for',
                side_effect=lambda _: httpx.Client(transport=httpx.MockTransport(serve))):
            release = check_for_update('https://example.test/manifest', current='1.9.0')
            self.assertEqual(release.version, '1.10.0')
            self.assertIsNone(check_for_update('https://example.test/manifest', current='1.10.0'))
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                download_update(release, lambda *args: None, Event(), directory=folder)
            self.assertFalse(list(Path(folder).iterdir()))
            submitted = actual
            progress = []
            path = download_update(release, lambda done,total: progress.append((done,total)), Event(), directory=folder)
            self.assertEqual(path.read_bytes(), actual)
            self.assertEqual(progress[-1], (len(actual), len(actual)))
