"""Build an allowlisted PyInstaller bundle and compile its Inno Setup installer."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FEED = 'https://github.com/longx37/voicechat-desktop/releases/latest/download/voicechat-update.json'
PUBLIC_ASSETS = ('assets/check.svg', 'assets/daily_letter_watercolor.png', 'assets/voicechat.ico')
WORKER_FILES = ('tts_worker.py', 'core.py', 'profile_paths.py', 'stories.py', 'player.py', 'proper_names.py')


def build(args):
    if not re.fullmatch(r'[0-9]{1,5}(\.[0-9]{1,5}){2}', args.version):
        raise SystemExit('Expected a numerical version such as 0.1.0.')
    output = Path(args.output).resolve()
    intermediate = ROOT / 'build' / args.version
    intermediate.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    config = intermediate / 'release-config.json'
    config.write_text(json.dumps({'version':args.version, 'feed':args.feed}), encoding='utf-8')
    bundle_root = intermediate / 'bundle'
    command = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--windowed', '--onedir',
               '--name', 'VoiceChat', '--paths', str(ROOT), '--distpath', str(bundle_root),
               '--workpath', str(intermediate / 'work'), '--specpath', str(intermediate),
               '--icon', str(ROOT / 'assets/voicechat.ico'),
               '--add-data', f'{config}{os.pathsep}.']
    for entry in (*PUBLIC_ASSETS, *WORKER_FILES, 'roles.example.json', 'speech-runtime.example.json'):
        path = ROOT / entry
        command.extend(('--add-data', f'{path}{os.pathsep}{Path(entry).parent}'))
    windows = Path(os.environ['SystemRoot'])
    build_path = (Path(sys.executable).parent, Path(sys.base_prefix), windows / 'System32', windows)
    environment = {**os.environ, 'PATH':os.pathsep.join(map(str, build_path))}
    subprocess.run([*command, str(ROOT / 'release_tools/launch.py')], cwd=ROOT, env=environment, check=True)
    iscc = args.iscc or Path(os.environ['LOCALAPPDATA']) / 'Programs/Inno Setup 6/ISCC.exe'
    subprocess.run([str(iscc), f'/DAppVersion={args.version}', f'/DBundleDir={bundle_root / "VoiceChat"}',
                    f'/DOutputFolder={output}', str(ROOT / 'release_tools/VoiceChat.iss')], cwd=ROOT, check=True)
    setup = output / 'VoiceChat-Setup.exe'
    hasher = sha256()
    with setup.open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            hasher.update(chunk)
    manifest = {'schema':1, 'version':args.version, 'notes':args.notes,
                'url':args.asset_url or f'https://github.com/longx37/voicechat-desktop/releases/download/v{args.version}/{setup.name}',
                'size':setup.stat().st_size, 'sha256':hasher.hexdigest()}
    (output / 'voicechat-update.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print(setup)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--version', default='0.1.1')
    parser.add_argument('--feed', default=DEFAULT_FEED)
    parser.add_argument('--asset-url')
    parser.add_argument('--notes', default='Windows 安装版，支持应用内更新和旧版数据迁移。')
    parser.add_argument('--output', default=ROOT / 'dist')
    parser.add_argument('--iscc')
    build(parser.parse_args())
