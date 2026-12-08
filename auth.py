"""Official ChatGPT local-app OAuth; independent of Codex's credentials."""
import base64
import ctypes
from ctypes import wintypes
import hashlib
import json
import secrets
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt

from core import DATA, atomic_json

ISSUER = 'https://auth.openai.com'
RESOURCE = 'https://api.openai.com/v1'
TOKEN_URL = ISSUER + '/api/accounts/oauth/token'
SCOPES = 'openid profile email offline_access resource.invoke chatgpt.tokens.use.direct'


class Cancelled(Exception):
    pass


def check_cancel(cancel):
    if cancel.is_set():
        raise Cancelled('已取消')


def dpapi(data, decrypt=False):
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_byte))]
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)))
    target = Blob()
    crypt = ctypes.windll.crypt32
    if decrypt:
        ok = crypt.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1,
                                      ctypes.byref(target))
    else:
        ok = crypt.CryptProtectData(ctypes.byref(source), 'VoiceChat', None, None, None, 1,
                                    ctypes.byref(target))
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(target.data, ctypes.c_void_p))


def api_error(response):
    if response.is_success:
        return
    # Never echo response bodies, callback codes, or authorization headers.
    messages = {401: '登录已失效，请重新登录。', 403: '账号尚未获准使用此功能或模型。',
                429: '已达到使用额度或请求频率限制，请稍后重试。'}
    raise RuntimeError(messages.get(response.status_code, f'服务请求失败（HTTP {response.status_code}）。'))


class Auth:
    def __init__(self, directory=None):
        self.directory = directory or DATA
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / 'accounts.bin'
        self.host_path = self.directory / 'host.json'
        if not self.host_path.exists():
            atomic_json(self.host_path, {'host_id': 'urn:uuid:' + str(uuid.uuid4())})
        self.host = json.loads(self.host_path.read_text(encoding='utf-8'))['host_id']
        self.lock = threading.Lock()
        self.save_lock = threading.Lock()
        self.accounts = []
        self.active = None
        if self.path.exists():
            stored = json.loads(dpapi(self.path.read_bytes(), decrypt=True))
            self.accounts = stored['accounts']
            self.active = stored.get('active')

    def save(self):
        with self.save_lock:
            encrypted = dpapi(json.dumps({'accounts': self.accounts, 'active': self.active}).encode())
            temp = self.path.with_suffix('.tmp')
            temp.write_bytes(encrypted)
            temp.replace(self.path)

    def account(self):
        return next((a for a in self.accounts if a['client_id'] == self.active), None)

    def sign_in(self, cancel, notify, returning=None):
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        callback = {}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                parsed = urlsplit(self.path)
                params = parse_qs(parsed.query)
                valid = parsed.path == '/auth/callback' and secrets.compare_digest(
                    params.get('state', [''])[0], state)
                self.send_response(200 if valid else 400)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Referrer-Policy', 'no-referrer')
                self.end_headers()
                self.wfile.write(('登录回调已收到，可以返回 VoiceChat。' if valid else '无效的登录回调。').encode())
                if valid:
                    callback.update({k: v[0] for k, v in params.items()})

        with HTTPServer(('127.0.0.1', 0), Handler) as server:
            server.timeout = 0.25
            redirect = f'http://127.0.0.1:{server.server_port}/auth/callback'
            params = {'client_id': returning['client_id'] if returning else 'dynamic_agent_client',
                      'ext_agent_host_id': self.host, 'redirect_uri': redirect,
                      'response_type': 'code', 'scope': SCOPES, 'resource': RESOURCE,
                      'state': state, 'nonce': nonce, 'code_challenge_method': 'S256',
                      'code_challenge': challenge}
            if returning:
                if returning.get('id_token'):
                    params['id_token_hint'] = returning['id_token']
            else:
                params['agent_name_hint'] = 'VoiceChat'
            notify('请在浏览器登录，并授权 VoiceChat 使用 ChatGPT 订阅额度。')
            webbrowser.open(ISSUER + '/api/accounts/authorize?' + urlencode(params))
            deadline = time.monotonic() + 300
            while not callback:
                check_cancel(cancel)
                if time.monotonic() > deadline:
                    raise RuntimeError('登录等待超时，请再次点击登录。')
                server.handle_request()
        check_cancel(cancel)
        if callback.get('error'):
            raise RuntimeError('登录未获授权，请重新登录并允许使用 ChatGPT 额度。')
        client_id = callback.get('client_id') or (returning or {}).get('client_id')
        if not client_id or client_id == 'dynamic_agent_client' or not callback.get('code'):
            raise RuntimeError('注册未完成：缺少客户端标识或授权码。')
        if returning and client_id != returning['client_id']:
            raise RuntimeError('登录返回了不同的客户端标识，已拒绝替换账号。')
        # Preserve issued registrations even if the one-time exchange later fails.
        if not returning:
            with self.lock:
                self.accounts.append({'client_id': client_id, 'email': '待完成登录'})
                self.save()
        with httpx.Client(timeout=30) as client:
            response = client.post(TOKEN_URL, data={'grant_type': 'authorization_code',
                'client_id': client_id, 'code': callback['code'], 'code_verifier': verifier,
                'redirect_uri': redirect, 'resource': RESOURCE})
            api_error(response)
            tokens = response.json()
            discovery = client.get(ISSUER + '/.well-known/openid-configuration')
            api_error(discovery)
            config = discovery.json()
            if config.get('issuer') != ISSUER or urlsplit(config['jwks_uri']).netloc != 'auth.openai.com':
                raise RuntimeError('登录服务配置验证失败。')
            keys_response = client.get(config['jwks_uri'])
            api_error(keys_response)
            identity = verify_identity(tokens['id_token'], keys_response.json(), client_id, nonce)
        if returning and returning.get('subject') and identity['sub'] != returning['subject']:
            raise RuntimeError('登录账号与原账号不一致，请使用添加账号。')
        scopes = tokens.get('scope', '').split()
        if 'chatgpt.tokens.use.direct' not in scopes:
            raise RuntimeError('账号未授权订阅额度使用，请重新登录授权。')
        check_cancel(cancel)
        record = {**tokens, 'client_id': client_id, 'subject': identity['sub'],
                  'email': identity.get('email', 'ChatGPT 账号'),
                  'scopes': scopes, 'expires_at': time.time() + tokens.get('expires_in', 3600)}
        with self.lock:
            self.accounts = [a for a in self.accounts if a['client_id'] != client_id] + [record]
            self.active = client_id
            self.save()
        return record['email']

    def access_token(self, account_id=None):
        with self.lock:
            record = (self.account() if account_id is None else
                      next((a for a in self.accounts if a['client_id'] == account_id), None))
            if not record or not record.get('access_token'):
                raise RuntimeError('请先使用 ChatGPT 登录。')
            if record['expires_at'] < time.time() + 90:
                with httpx.Client(timeout=30) as client:
                    response = client.post(TOKEN_URL, data={'grant_type': 'refresh_token',
                        'client_id': record['client_id'], 'refresh_token': record['refresh_token'],
                        'resource': RESOURCE})
                    api_error(response)
                    tokens = response.json()
                record.update(tokens)
                record['expires_at'] = time.time() + tokens.get('expires_in', 3600)
                if 'scope' in tokens:
                    record['scopes'] = tokens['scope'].split()
                self.save()
            if 'chatgpt.tokens.use.direct' not in record['scopes']:
                raise RuntimeError('请重新登录并允许使用订阅额度。')
            return record['access_token']

    def sign_out(self):
        record = self.account()
        confirmed = False
        if record and record.get('refresh_token'):
            with httpx.Client(timeout=15) as client:
                try:
                    config_response = client.get(ISSUER + '/.well-known/openid-configuration')
                    api_error(config_response)
                    endpoint = config_response.json()['revocation_endpoint']
                    if urlsplit(endpoint).scheme != 'https' or urlsplit(endpoint).netloc != 'auth.openai.com':
                        raise RuntimeError('无效的撤销地址。')
                    for _ in range(2):
                        result = client.post(endpoint, data={'token': record['refresh_token'],
                            'token_type_hint': 'refresh_token', 'client_id': record['client_id']})
                        if result.status_code == 200:
                            confirmed = True
                            break
                        time.sleep(0.5)
                except (httpx.HTTPError, RuntimeError, KeyError):
                    pass
        with self.lock:
            if record:
                for key in ('access_token', 'refresh_token', 'id_token', 'expires_at'):
                    record.pop(key, None)
            self.active = None
            self.save()
        return '已退出登录。' if confirmed else '已在本地退出；远端撤销未确认，可在 ChatGPT 设置中断开 VoiceChat。'


def verify_identity(token, jwks, client_id, nonce):
    header = jwt.get_unverified_header(token)
    if header.get('alg') != 'RS256':
        raise RuntimeError('不支持的登录签名算法。')
    key_data = next((k for k in jwks['keys'] if k.get('kid') == header.get('kid')), None)
    if key_data is None:
        raise RuntimeError('登录签名密钥不存在。')
    key = jwt.PyJWK.from_dict(key_data).key
    claims = jwt.decode(token, key, algorithms=['RS256'], issuer=ISSUER, audience=client_id,
                        leeway=5, options={'require': ['sub', 'exp', 'iat', 'nonce']})
    if not isinstance(claims['sub'], str) or not claims['sub'] or not secrets.compare_digest(claims['nonce'], nonce):
        raise RuntimeError('登录身份验证失败。')
    return claims
