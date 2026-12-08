"""Locate the installed user profile and import source-era data once."""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
from contextlib import closing, contextmanager
from tempfile import TemporaryDirectory


APP = Path(__file__).resolve().parent
FROZEN = bool(getattr(sys, 'frozen', False))
USER_HOME = Path(os.environ.get('VOICECHAT_PROFILE_DIR') or
                 (Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local')) / 'VoiceChat'))
DATA = Path(os.environ['VOICECHAT_DATA_DIR']) if 'VOICECHAT_DATA_DIR' in os.environ else (
    USER_HOME / 'data' if FROZEN else APP / 'data')
ROOT = DATA.parent if FROZEN or 'VOICECHAT_DATA_DIR' in os.environ else APP.parent
CHARACTERS = DATA / 'characters' if FROZEN or 'VOICECHAT_DATA_DIR' in os.environ else APP / 'characters'
USER_ASSETS = DATA / 'assets' if FROZEN else APP / 'assets'
LEGACY_MARKER = USER_HOME / 'legacy-source.txt'


def speech_python_launch(python):
    """Launch uv's Windows CPython venv without its embedded interpreter path."""
    if os.name != 'nt' or python.name.lower() != 'python.exe' or python.parent.name.lower() != 'scripts':
        return python, {}
    config = python.parent.parent / 'pyvenv.cfg'
    if not config.is_file():
        return python, {}
    metadata = {}
    for line in config.read_text(encoding='utf-8-sig').splitlines():
        key, equals, value = line.partition('=')
        if equals:
            metadata[key.strip().lower()] = value.strip()
    if 'uv' not in metadata or metadata.get('implementation', '').lower() != 'cpython':
        return python, {}
    home = Path(metadata.get('home', ''))
    executable = home / 'python.exe'
    if not home.is_absolute() or not executable.is_file():
        raise FileNotFoundError('TTS 虚拟环境配置中的 Python 不存在，请修复语音运行环境。')
    # This is the same environment marker used by CPython's Windows venv launcher.
    return executable, {'__PYVENV_LAUNCHER__': str(python)}


def register_legacy_install(source):
    if (source / 'data/settings.json').is_file() or (source / 'data/history.sqlite3').is_file():
        LEGACY_MARKER.parent.mkdir(parents=True, exist_ok=True)
        LEGACY_MARKER.write_text(str(source.resolve()), encoding='utf-8')


@contextmanager
def external_program():
    if not FROZEN or os.name != 'nt':
        yield
        return
    import ctypes
    kernel = ctypes.windll.kernel32
    kernel.SetDllDirectoryW(None)
    try:
        yield
    finally:
        kernel.SetDllDirectoryW(str(APP))


def import_legacy_profile(source, destination):
    """Copy a legacy profile atomically, leaving the original intact."""
    if destination.exists():
        return False
    legacy = source / 'data'
    if not ((legacy / 'settings.json').is_file() or (legacy / 'history.sqlite3').is_file()):
        raise ValueError('所选旧目录缺少 data/settings.json 和 data/history.sqlite3。')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='voicechat-migrate-', dir=destination.parent) as temporary:
        stage = Path(temporary) / 'data'
        stage.mkdir()
        for name in ('settings.json', 'roles.json', 'speech-runtime.json', 'scene-catalog.json',
                     'player.json', 'host.json', 'accounts.bin', 'api_services.bin'):
            original = legacy / name
            if original.is_file():
                shutil.copy2(original, stage / name)
        _normalize_paths(stage, source.parent)
        for name, key in (('scene-catalog.json', 'catalog'), ('settings.json', 'background')):
            path = stage / name
            if not path.is_file():
                continue
            config = json.loads(path.read_text(encoding='utf-8'))
            value = config.get(key)
            if isinstance(value, str) and value:
                asset = Path(value)
                if asset.is_relative_to(source / 'assets'):
                    config[key] = str(destination / 'assets' / asset.relative_to(source / 'assets'))
                    path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding='utf-8')
        database = legacy / 'history.sqlite3'
        if database.is_file():
            _copy_history(database, stage / database.name, legacy / 'audio', destination / 'audio')
        if (legacy / 'audio').is_dir():
            shutil.copytree(legacy / 'audio', stage / 'audio', ignore=shutil.ignore_patterns('.work'))
        if (source / 'characters').is_dir():
            shutil.copytree(source / 'characters', stage / 'characters')
        if (source / 'assets').is_dir():
            shutil.copytree(source / 'assets', stage / 'assets')
        if destination.exists():
            return False
        try:
            os.rename(stage, destination)
        except FileExistsError:
            return False
    return True


def _normalize_paths(stage, legacy_root):
    def absolute(value):
        return str(legacy_root / value) if isinstance(value, str) and value else value

    for name in ('roles.json', 'speech-runtime.json'):
        path = stage / name
        if not path.is_file():
            continue
        config = json.loads(path.read_text(encoding='utf-8'))
        if name == 'roles.json':
            for role in config.values():
                if 'folder' in role:
                    role['folder'] = absolute(role['folder'])
                if 'reference_presets' in role:
                    role['reference_presets'] = {
                        tone: absolute(value) for tone, value in role['reference_presets'].items()
                    }
        else:
            config = {key: absolute(value) for key, value in {'repo':'Irodori-TTS', **config}.items()}
        path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding='utf-8')


def _copy_history(source, destination, old_audio, new_audio):
    def relocate(value):
        path = Path(value)
        return str(new_audio / path.relative_to(old_audio)) if path.is_relative_to(old_audio) else value

    with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True)) as original, \
         closing(sqlite3.connect(destination)) as target, target:
        original.backup(target)
        tables = {row[0] for row in target.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ('messages', 'daily_letters'):
            if table not in tables:
                continue
            for row, audio in target.execute(f'SELECT rowid,audio FROM {table} WHERE audio IS NOT NULL').fetchall():
                target.execute(f'UPDATE {table} SET audio=? WHERE rowid=?', (relocate(audio), row))
        if 'speech_job' in tables:
            for slot, payload in target.execute('SELECT slot,payload FROM speech_job').fetchall():
                job = json.loads(payload)
                job['output'] = relocate(job['output'])
                target.execute('UPDATE speech_job SET payload=? WHERE slot=?', (json.dumps(job), slot))
