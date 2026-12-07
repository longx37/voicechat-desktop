import json
from pathlib import Path
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from unittest.mock import patch
import unittest

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auth import Auth, ISSUER, verify_identity


class AuthTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(cls.private.public_key()))
        cls.public['kid'] = 'test-key'
        cls.jwks = {'keys': [cls.public]}

    def token(self, **overrides):
        claims = {'iss': ISSUER, 'aud': 'issued-client', 'sub': 'user', 'exp': time.time()+300,
                  'iat': time.time(), 'nonce': 'expected', **overrides}
        return jwt.encode(claims, self.private, algorithm='RS256', headers={'kid': 'test-key'})

    def test_reject_wrong_identity_expiry_nonce_and_signature(self):
        self.assertEqual(verify_identity(self.token(), self.jwks, 'issued-client', 'expected')['sub'], 'user')
        for overrides in ({'iss':'https://bad.example'}, {'aud':'wrong'}, {'exp':time.time()-100}, {'nonce':'wrong'}):
            with self.assertRaises(Exception):
                verify_identity(self.token(**overrides), self.jwks, 'issued-client', 'expected')
        other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        wrong_key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(other.public_key()))
        wrong_key['kid'] = 'test-key'
        with self.assertRaises(jwt.InvalidSignatureError):
            verify_identity(self.token(), {'keys':[wrong_key]}, 'issued-client', 'expected')

    def test_real_loopback_pkce_and_encrypted_restart(self):
        pending = {}
        real_client = httpx.Client

        def open_browser(url):
            pending.update({k:v[0] for k,v in parse_qs(urlsplit(url).query).items()})
            self.assertEqual(pending['client_id'], 'dynamic_agent_client')
            self.assertIn('chatgpt.tokens.use.direct', pending['scope'])
            def callback():
                with real_client(trust_env=False) as client:
                    bad = client.get(pending['redirect_uri'] + '?' + urlencode({'state':'wrong', 'code':'ignored'}))
                    self.assertEqual(bad.status_code, 400)
                    good = client.get(pending['redirect_uri'] + '?' + urlencode(
                        {'state':pending['state'], 'code':'one-time', 'client_id':'issued-client'}))
                    self.assertEqual(good.status_code, 200)
            threading.Thread(target=callback, daemon=True).start()
            return True

        def handle(request):
            if request.url.path.endswith('/oauth/token'):
                form = parse_qs(request.content.decode())
                self.assertEqual(form['client_id'], ['issued-client'])
                self.assertEqual(form['redirect_uri'], [pending['redirect_uri']])
                import hashlib, base64
                digest = base64.urlsafe_b64encode(hashlib.sha256(form['code_verifier'][0].encode()).digest()).decode().rstrip('=')
                self.assertEqual(digest, pending['code_challenge'])
                return httpx.Response(200, json={'access_token':'test-access', 'refresh_token':'test-refresh',
                    'id_token':self.token(nonce=pending['nonce']), 'scope':pending['scope'], 'expires_in':3600})
            if request.url.path.endswith('openid-configuration'):
                return httpx.Response(200, json={'issuer':ISSUER,'jwks_uri':ISSUER+'/.well-known/jwks.json'})
            return httpx.Response(200, json=self.jwks)

        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            auth = Auth(directory)
            with patch('auth.webbrowser.open', side_effect=open_browser), patch('auth.httpx.Client',
                    side_effect=lambda **kw: real_client(transport=httpx.MockTransport(handle), **kw)):
                auth.sign_in(threading.Event(), lambda _: None)
            self.assertEqual(auth.access_token(), 'test-access')
            self.assertNotIn(b'test-refresh', auth.path.read_bytes())
            restored = Auth(directory)
            self.assertEqual(restored.host, auth.host)
            self.assertEqual(restored.account()['subject'], 'user')
            self.assertEqual(restored.access_token(), 'test-access')


if __name__ == '__main__':
    unittest.main()
