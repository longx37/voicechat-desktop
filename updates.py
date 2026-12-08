"""Versioned update feed and verified Windows installer downloads."""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile

import httpx

from profile_paths import APP, FROZEN, USER_HOME, external_program


DEFAULT_FEED = 'https://github.com/longx37/voicechat-desktop/releases/latest/download/voicechat-update.json'
RELEASE_CONFIG = APP / 'release-config.json'
CONFIG = json.loads(RELEASE_CONFIG.read_text(encoding='utf-8')) if RELEASE_CONFIG.is_file() else {}
VERSION = CONFIG.get('version', '0.1.0')
FEED = CONFIG.get('feed', DEFAULT_FEED)
SETUP_NAME = 'VoiceChat-Setup.exe'
MAX_INSTALLER = 1024 ** 3


@dataclass(frozen=True)
class Update:
    version: str
    notes: str
    url: str
    size: int
    digest: str


def version_tuple(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}', value):
        raise ValueError('更新清单的版本号无效。')
    return tuple(map(int, value.split('.')))


def client_for(feed):
    origin = httpx.URL(feed)
    loopback = '127.0.0.1' if origin.host == '127.0.0.1' else None

    def check_transport(request):
        url = request.url
        if (not url.host or url.username or url.password or
                (url.scheme != 'https' and not (url.scheme == 'http' and loopback == url.host))):
            raise ValueError('更新地址必须使用 HTTPS。')

    return httpx.Client(follow_redirects=True, max_redirects=5, timeout=httpx.Timeout(30, connect=12),
                        trust_env=not loopback, event_hooks={'request':[check_transport]},
                        headers={'User-Agent': f'VoiceChat/{VERSION}', 'Accept-Encoding': 'identity'})


def check_for_update(feed=FEED, current=VERSION):
    with client_for(feed) as client, client.stream('GET', feed) as response:
        if response.status_code == 404:
            raise ValueError('没有找到发布清单。请稍后重试。')
        response.raise_for_status()
        raw = bytearray()
        for chunk in response.iter_bytes():
            raw.extend(chunk)
            if len(raw) > 256 * 1024:
                raise ValueError('更新清单过大。')
    payload = json.loads(raw)
    if not isinstance(payload, dict) or payload.get('schema') != 1:
        raise ValueError('无法识别更新清单。')
    version = payload.get('version')
    if version_tuple(version) <= version_tuple(current):
        return None
    url = payload.get('url')
    size = payload.get('size')
    digest = payload.get('sha256')
    notes = payload.get('notes', '')
    if (not isinstance(url, str) or not url or type(size) is not int or not 1 <= size <= MAX_INSTALLER
            or not isinstance(digest, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', digest)
            or not isinstance(notes, str)):
        raise ValueError('更新清单缺少有效的安装包地址、长度或校验值。')
    return Update(version, notes, url, size, digest.lower())


def download_update(update, progress, cancel, *, feed=FEED, directory=None):
    folder = Path(directory) if directory is not None else USER_HOME / 'updates' / update.version
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / SETUP_NAME
    partial = None
    digest = sha256()
    count = 0
    try:
        with client_for(feed) as client, client.stream('GET', update.url) as response:
            response.raise_for_status()
            with NamedTemporaryFile(dir=folder, suffix='.part', delete=False) as output:
                partial = Path(output.name)
                for chunk in response.iter_bytes(chunk_size=128 * 1024):
                    if cancel.is_set():
                        raise ValueError('下载已取消。')
                    count += len(chunk)
                    if count > update.size:
                        raise ValueError('下载大小与发布清单不一致。')
                    digest.update(chunk)
                    output.write(chunk)
                    progress(count, update.size)
        if cancel.is_set():
            raise ValueError('下载已取消。')
        if count != update.size:
            raise ValueError('下载未完成，文件长度与发布清单不符。')
        if digest.hexdigest() != update.digest:
            raise ValueError('安装包 SHA-256 校验失败，请重新下载。')
        with partial.open('rb') as source:
            if source.read(2) != b'MZ':
                raise ValueError('下载内容不是 Windows 安装程序。')
        os.replace(partial, target)
        return target
    finally:
        if partial is not None:
            partial.unlink(missing_ok=True)


def installed_copy():
    return FROZEN and (Path(sys.executable).parent / 'unins000.exe').is_file()


def start_installer(path):
    if not installed_copy():
        raise ValueError('请从已安装的 VoiceChat 中运行更新。')
    with external_program():
        subprocess.Popen([str(path), '/SILENT', '/NORESTART', '/RESTARTEXITCODE=3010',
                          f'/VoiceChatUpdatePID={os.getpid()}', f'/DIR={Path(sys.executable).parent}'],
                         cwd=str(Path(path).parent), close_fds=True,
                         env={**os.environ, 'PYINSTALLER_RESET_ENVIRONMENT':'1'})
