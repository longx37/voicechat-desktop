"""API-key service settings and provider-specific chat options."""
import json
from urllib.parse import urlsplit

from auth import dpapi

SERVICES = {
    'chatgpt': {'name': 'ChatGPT 订阅', 'base_url': '', 'models': []},
    'deepseek': {'name': 'DeepSeek', 'base_url': 'https://api.deepseek.com',
                 'models': ['deepseek-flash', 'deepseek-v4-pro']},
    'qwen': {'name': '千问 · 阿里云百炼',
             'base_url': 'https://dashscope.aliyuncs.com/compatible-mode/v1',
             'models': ['qwen-plus', 'qwen-flash', 'qwen4-max']},
    'custom': {'name': '自定义 · OpenAI 兼容', 'base_url': '', 'models': []},
}


def normalize_url(value):
    value = value.strip().rstrip('/')
    parsed = urlsplit(value)
    local = parsed.hostname in ('localhost', '127.0.0.1', '::1')
    if not parsed.hostname or (parsed.scheme != 'https' and not (parsed.scheme == 'http' and local)):
        raise ValueError('请填写 HTTPS 接口地址；本机服务也可以使用 http://127.0.0.1。')
    if '{' in value or '}' in value or parsed.hostname.lower().startswith(('workspaceid.', 'llm-xxx.')):
        raise ValueError('这是文档示例地址，请将 WorkspaceId 替换为实际业务空间 ID，或复制控制台的 API Host。')
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('接口地址不能包含账号、密码、查询参数或片段。')
    if parsed.path.endswith(('/chat/completions', '/responses', '/models')):
        raise ValueError('请填写 Base URL，不要包含 /chat/completions、/responses 或 /models。')
    return value


class ServiceStore:
    def __init__(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / 'api_services.bin'
        self.values = json.loads(dpapi(self.path.read_bytes(), True)) if self.path.exists() else {}

    def get(self, provider):
        return {'provider': provider, 'base_url': SERVICES[provider]['base_url'], 'api_key': '',
                **self.values.get(provider, {})}

    def set(self, provider, base_url, api_key):
        if provider == 'chatgpt':
            raise ValueError('ChatGPT 订阅使用官方登录。')
        value = {'provider': provider, 'base_url': normalize_url(base_url), 'api_key': api_key.strip()}
        encrypted_values = {**self.values, provider: value}
        encrypted = dpapi(json.dumps(encrypted_values).encode())
        temporary = self.path.with_suffix('.tmp')
        temporary.write_bytes(encrypted)
        temporary.replace(self.path)
        self.values = encrypted_values


def model_info(provider, model):
    efforts = []
    if provider == 'deepseek' and (model == 'deepseek-flash' or model.startswith('deepseek-v4-')):
        efforts = ['none', 'low', 'high', 'max']
    if provider == 'qwen':
        hybrid = ('qwen-plus', 'qwen-flash', 'qwen3.8-max', 'qwen3.8-flash',
                  'qwen3.7-plus', 'qwen3.7-flash', 'qwen3.6-plus', 'qwen3.6-flash',
                  'qwen3.5-plus', 'qwen3.5-flash')
        if any(model == name or model.startswith(name + '-') for name in hybrid):
            efforts = ['none', 'enabled']
        if model == 'qwen4-max' or model.startswith('qwen4-max-20'):
            efforts = ['none', 'low', 'high', 'xhigh']
    result = {'id': model, 'name': model, 'efforts': [{'effort': e} for e in efforts]}
    if provider == 'qwen' and (model == 'qwen4-max' or model.startswith('qwen4-max-20')):
        result['default_effort'] = 'high'
    return result


def reasoning_fields(provider, model, effort):
    if effort is None:
        return {}
    if effort not in [e['effort'] for e in model_info(provider, model)['efforts']]:
        raise ValueError('此服务或模型不支持所选推理设置，请使用自动模式。')
    if provider == 'deepseek':
        return {'thinking': {'type': 'disabled'}} if effort == 'none' else {
            'thinking': {'type': 'enabled'}, 'reasoning_effort': effort}
    if model == 'qwen4-max' or model.startswith('qwen4-max-20'):
        return {'reasoning_effort': effort}
    return {'enable_thinking': effort == 'enabled'}


def validate_service(service):
    base = normalize_url(service['base_url'])
    if not service.get('api_key'):
        raise ValueError('请先在设置中填写此服务的 API Key。')
    return base


def service_error(response):
    if response.is_success:
        return
    if response.status_code == 403:
        try:
            error = response.json().get('error', {})
        except ValueError:
            error = {}
        if isinstance(error, dict) and error.get('message') == 'Workspace endpoint access denied.':
            raise RuntimeError('业务空间端点拒绝访问。请核对 API Key 的所属业务空间、接入地址和该空间的模型调用权限。')
    messages = {400: 'API 参数或模型不受支持，请检查模型 ID 和推理设置。',
                401: 'API Key 验证失败，请检查密钥及接口地域。',
                402: 'API 服务余额不足，请在对应平台检查。',
                403: 'API 访问被拒绝，请检查业务空间、模型权限及服务开通状态。',
                404: '接口或模型不存在。可检查地址，或手动填写模型 ID。',
                429: 'API 服务额度或请求频率已达到限制，请稍后重试。'}
    raise RuntimeError(messages.get(response.status_code, f'API 服务请求失败（HTTP {response.status_code}）。'))
