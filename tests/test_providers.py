import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import chat
from providers import ServiceStore, reasoning_fields, normalize_url, model_info, service_error


def completion(model='served-model', finish='stop'):
    events = [
        {'model': model, 'choices':[{'index':0, 'delta':{'reasoning_content':'ignored private thinking'}, 'finish_reason':None}]},
        {'model': model, 'choices':[{'index':0, 'delta':{'content':'{"ja":"こんにちは。","zh":"你好。"}'}, 'finish_reason':None}]},
        {'model': model, 'choices':[{'index':0, 'delta':{}, 'finish_reason':finish}]}]
    return '\n\n'.join('data: '+json.dumps(e) for e in events) + '\n\ndata: [DONE]\n\n'


class ProviderTest(unittest.TestCase):
    def test_key_storage_is_encrypted_and_provider_specific(self):
        with tempfile.TemporaryDirectory() as folder:
            store = ServiceStore(Path(folder))
            store.set('deepseek', 'https://api.deepseek.com/', 'secret-deepseek')
            store.set('qwen', 'https://dashscope.aliyuncs.com/compatible-mode/v1', 'secret-qwen')
            restored = ServiceStore(Path(folder))
            self.assertEqual(restored.get('deepseek')['api_key'], 'secret-deepseek')
            self.assertEqual(restored.get('qwen')['api_key'], 'secret-qwen')
            self.assertEqual(restored.get('custom')['api_key'], '')
            self.assertNotIn(b'secret-', store.path.read_bytes())
            self.assertEqual(normalize_url('http://127.0.0.1:8080/v1/'), 'http://127.0.0.1:8080/v1')
            for bad in ('https://host/v1?key=secret', 'http://public.example/v1', 'https://host/v1/chat/completions',
                        'https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1'):
                with self.assertRaises(ValueError):
                    normalize_url(bad)

    def test_provider_reasoning_is_not_interchangeable(self):
        self.assertEqual(reasoning_fields('deepseek','deepseek-flash','max'),
                         {'thinking':{'type':'enabled'},'reasoning_effort':'max'})
        self.assertEqual(reasoning_fields('deepseek','deepseek-v4-pro','none'), {'thinking':{'type':'disabled'}})
        self.assertEqual(reasoning_fields('qwen','qwen-plus','enabled'), {'enable_thinking':True})
        self.assertEqual(reasoning_fields('qwen','qwen4-max','none'), {'reasoning_effort':'none'})
        self.assertEqual(reasoning_fields('qwen','qwen4-max','xhigh'), {'reasoning_effort':'xhigh'})
        self.assertEqual(model_info('qwen','qwen4-max')['default_effort'], 'high')
        self.assertEqual(reasoning_fields('custom','unknown',None), {})
        for provider, model, effort in (('qwen','qwen-plus','max'), ('custom','unknown','high'), ('deepseek','unknown','high')):
            with self.assertRaises(ValueError):
                reasoning_fields(provider, model, effort)

    def test_workspace_denial_has_actionable_message_without_echoing_response(self):
        response = httpx.Response(403,json={'error':{'code':'access_denied','message':'Workspace endpoint access denied.'}})
        with self.assertRaisesRegex(RuntimeError, '所属业务空间'):
            service_error(response)
        response = httpx.Response(403,json={'error':{'message':'untrusted response with secret'}})
        with self.assertRaises(RuntimeError) as caught:
            service_error(response)
        self.assertNotIn('secret', str(caught.exception))

    def test_requests_use_provider_key_endpoint_and_parameters(self):
        original = httpx.AsyncClient
        auth = Mock()
        auth.access_token.side_effect = AssertionError('ChatGPT credentials must not be used')
        requests = []

        def handle(request):
            requests.append(request)
            return httpx.Response(200, text=completion())

        history = [{'role':'user','text':'你好','translation':''}]
        cases = [
            ('deepseek', 'https://api.deepseek.com', 'deepseek-flash', 'max', {'thinking':{'type':'enabled'},'reasoning_effort':'max'}),
            ('qwen', 'https://dashscope.aliyuncs.com/compatible-mode/v1', 'qwen-plus', 'enabled', {'enable_thinking':True}),
            ('qwen', 'https://ws-test.cn-beijing.maas.aliyuncs.com/compatible-mode/v1', 'qwen4-max', 'low',
             {'reasoning_effort':'low', 'preserve_thinking':False}),
            ('custom', 'https://my-provider.example/v1', 'custom-model', None, {})]
        with patch('core.instructions', return_value='角色设定'), patch('chat.httpx.AsyncClient', side_effect=lambda **kw: original(transport=httpx.MockTransport(handle), **kw)):
            for provider, base, model, effort, fields in cases:
                result = chat.reply(auth,'demo',history,model,threading.Event(),effort,
                                    {'provider':provider,'base_url':base,'api_key':provider+'-key'})
                request = requests[-1]
                body = json.loads(request.content)
                self.assertEqual(str(request.url), base+'/chat/completions')
                self.assertEqual(request.headers['Authorization'], 'Bearer '+provider+'-key')
                self.assertEqual(body['messages'][0]['role'],'system')
                self.assertEqual(body['messages'][-1]['content'],'你好')
                self.assertNotIn('instructions',body)
                self.assertNotIn('reasoning',body)
                for key, value in fields.items():
                    self.assertEqual(body[key], value)
                self.assertEqual(result['ja'],'こんにちは。')
                self.assertIn('served-model',result['model'])
        auth.access_token.assert_not_called()

    def test_model_list_uses_key_not_subscription(self):
        original = httpx.Client
        auth = Mock()
        def handle(request):
            self.assertEqual(str(request.url),'https://api.deepseek.com/models')
            self.assertEqual(request.headers['Authorization'],'Bearer deepseek-key')
            return httpx.Response(200,json={'data':[{'id':'deepseek-flash'}]})
        with patch('chat.httpx.Client',side_effect=lambda **kw: original(transport=httpx.MockTransport(handle), **kw)):
            models = chat.list_models(auth, threading.Event(), {'provider':'deepseek','base_url':'https://api.deepseek.com','api_key':'deepseek-key'})
        self.assertIn('max',[e['effort'] for e in models[0]['efforts']])
        auth.access_token.assert_not_called()

    def test_truncated_or_reasoning_only_reply_is_not_accepted(self):
        cancel = threading.Event()
        for finish in ('length','content_filter'):
            with self.assertRaises(RuntimeError):
                chat.read_chat_events(completion(finish=finish).splitlines(),cancel)
        with self.assertRaises(RuntimeError):
            chat.read_chat_events(['data: '+json.dumps({'choices':[{'delta':{'content':'partial'},'finish_reason':None}]}),'data: [DONE]'],cancel)

    def test_qwen_workspace_catalog_paginates_and_uses_native_endpoint(self):
        original = httpx.Client
        calls = []
        cancel = threading.Event()
        service = {'provider':'qwen', 'base_url':'https://ws-test.cn-beijing.maas.aliyuncs.com/compatible-mode/v1', 'api_key':'qwen-key'}
        def handle(request):
            calls.append(request)
            self.assertEqual(request.url.path, '/api/v1/models')
            self.assertEqual(request.headers['Authorization'], 'Bearer qwen-key')
            self.assertEqual(request.url.params['capabilities'], 'TG')
            page = int(request.url.params['page_no'])
            models = [{'model':f'qwen-test-{i}'} for i in range(20)] if page == 1 else [{'model':'qwen4-max'}]
            return httpx.Response(200,json={'success':True,'output':{'total':21,'models':models}})
        with patch('chat.httpx.Client',side_effect=lambda **kw: original(transport=httpx.MockTransport(handle), **kw)):
            models = chat.list_models(Mock(), cancel, service)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(models), 21)
        self.assertEqual(models[-1]['id'], 'qwen4-max')
        self.assertIn('xhigh', [e['effort'] for e in models[-1]['efforts']])

    def test_qwen_workspace_list_can_fall_back_but_does_not_hide_auth_failure(self):
        original = httpx.Client
        status = [404]
        calls = []
        def handle(request):
            calls.append(request.url.path)
            if request.url.path == '/api/v1/models':
                return httpx.Response(status[0])
            return httpx.Response(200,json={'data':[{'id':'qwen4-max'}]})
        service = {'provider':'qwen','base_url':'https://ws-test.cn-beijing.maas.aliyuncs.com/compatible-mode/v1','api_key':'key'}
        with patch('chat.httpx.Client',side_effect=lambda **kw: original(transport=httpx.MockTransport(handle), **kw)):
            self.assertEqual(chat.list_models(Mock(),threading.Event(),service)[0]['id'], 'qwen4-max')
            self.assertEqual(calls, ['/api/v1/models', '/compatible-mode/v1/models'])
            status[0] = 401
            calls.clear()
            with self.assertRaisesRegex(RuntimeError, 'API Key'):
                chat.list_models(Mock(),threading.Event(),service)
            self.assertEqual(calls, ['/api/v1/models'])


if __name__ == '__main__':
    unittest.main()
