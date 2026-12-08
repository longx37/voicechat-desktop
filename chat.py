import asyncio
import json
from urllib.parse import urlsplit

import httpx

from auth import RESOURCE, api_error, check_cancel
from core import parse_reply
from persona import build_context, reply_expression_rules
from conversation_time import prepare_conversation
from providers import SERVICES, model_info, reasoning_fields, service_error, validate_service

EFFORT_LABELS = {'none': '无', 'minimal': '最低', 'low': '低', 'medium': '中',
                 'high': '高', 'xhigh': '极高', 'max': '最高'}
REASONING_LABELS = {**EFFORT_LABELS, 'enabled': '开启思考'}


def list_qwen_workspace_models(client, base, headers, cancel):
    endpoint = urlsplit(base)._replace(path='/api/v1/models').geturl()
    models = []
    page = 1
    while True:
        check_cancel(cancel)
        response = client.get(endpoint, headers=headers,
                              params={'page_no': page, 'page_size': 20, 'capabilities': 'TG'})
        if page == 1 and response.status_code in (404, 405):
            return None  # Some compatible gateways only expose the OpenAI model list.
        service_error(response)
        payload = response.json()
        output = payload.get('output', {})
        batch = output.get('models', [])
        if payload.get('success') is False or not isinstance(batch, list):
            raise RuntimeError('千问模型列表读取失败，请检查业务空间地址与权限。')
        models.extend(model_info('qwen', m['model']) for m in batch if isinstance(m.get('model'), str))
        if not batch or page * 20 >= output.get('total', 0):
            return list({m['id']: m for m in models}.values())
        page += 1


def list_models(auth, cancel, service=None):
    check_cancel(cancel)
    if service is not None:
        base = validate_service(service)
        with httpx.Client(timeout=30) as client:
            headers = {'Authorization': 'Bearer ' + service['api_key']}
            host = urlsplit(base).hostname
            models = None
            if (service['provider'] == 'qwen' and host.endswith('.maas.aliyuncs.com')
                    and not host.startswith(('trial.', 'token-plan.'))):
                models = list_qwen_workspace_models(client, base, headers, cancel)
            if models is None:
                response = client.get(base + '/models', headers=headers)
                service_error(response)
                models = [model_info(service['provider'], m['id']) for m in response.json().get('data', [])
                          if isinstance(m.get('id'), str)]
        if not models:
            raise RuntimeError('服务没有返回模型列表，可以手动填写模型 ID。')
        return models
    with httpx.Client(timeout=30) as client:
        response = client.get(RESOURCE + '/models', headers={'Authorization': 'Bearer ' + auth.access_token()})
        api_error(response)
        payload = response.json()
    models = []
    for model in payload.get('models', []):
        if model.get('visibility') != 'list':
            continue
        # Use the account's live model capabilities, not a hard-coded model list.
        efforts = [level for level in model.get('supported_reasoning_levels', [])
                   if isinstance(level, dict) and level.get('effort') in EFFORT_LABELS]
        models.append({'id': model['slug'], 'name': model.get('display_name', model['slug']),
                       'efforts': efforts, 'default_effort': model.get('default_reasoning_level')})
    if not models:
        raise RuntimeError('账号暂未返回可用聊天模型。请确认已授权订阅额度。')
    return models


def read_events(lines, cancel):
    parts = []
    completed = False
    reported_model = None
    payload_lines = []
    for line in lines:
        check_cancel(cancel)
        if line.startswith('data:'):
            payload_lines.append(line[5:].lstrip())
            continue
        if line != '' or not payload_lines:
            continue
        data = '\n'.join(payload_lines)
        payload_lines = []
        if data == '[DONE]':
            break
        event = json.loads(data)
        kind = event.get('type')
        if kind == 'response.output_text.delta':
            parts.append(event['delta'])
        elif kind == 'response.completed':
            completed = True
            reported_model = event.get('response', {}).get('model')
        elif kind in ('response.failed', 'response.incomplete', 'error'):
            error = event.get('response', {}).get('error') or event.get('error') or event
            code = error.get('code', kind) if isinstance(error, dict) else kind
            known = {'subscription_sharing_usage_limit_exceeded': 'ChatGPT 订阅额度已达到上限，请稍后再试。',
                     'subscription_sharing_usage_unavailable': '当前无法使用订阅额度，请检查 ChatGPT 授权设置。'}
            raise RuntimeError(known.get(code, 'AI 回复未完成，请重试。'))
    if not completed:
        raise RuntimeError('连接提前结束，AI 回复尚未完成，请重试。')
    return ''.join(parts), reported_model


def read_chat_events(lines, cancel):
    parts, completed, model = [], False, None
    for line in lines:
        check_cancel(cancel)
        if not line.startswith('data:'):
            continue
        data = line[5:].strip()
        if data == '[DONE]':
            break
        event = json.loads(data)
        if event.get('error'):
            raise RuntimeError('API 返回错误，回复未完成，请检查模型和账户配置。')
        model = event.get('model') or model
        for choice in event.get('choices', []):
            if choice.get('index', 0) != 0:
                continue
            # The speech model receives final reply text, never reasoning_content.
            content = choice.get('delta', {}).get('content')
            if content:
                parts.append(content)
            finish = choice.get('finish_reason')
            if finish == 'stop':
                completed = True
            elif finish:
                raise RuntimeError('API 回复被截断、过滤或未完成，请重试。')
    if not completed:
        raise RuntimeError('API 连接提前结束，回复未完成，请重试。')
    return ''.join(parts), model


async def stream_response(token, body, cancel, base_url=RESOURCE, protocol='responses'):
    async def request():
        async with httpx.AsyncClient(timeout=httpx.Timeout(300, connect=15)) as client:
            suffix = '/responses' if protocol == 'responses' else '/chat/completions'
            async with client.stream('POST', base_url + suffix,
                headers={'Authorization': 'Bearer ' + token}, json=body) as response:
                (api_error if protocol == 'responses' else service_error)(response)
                lines = []
                async for line in response.aiter_lines():
                    lines.append(line)
                    if line == 'data: [DONE]':
                        break
                return (read_events if protocol == 'responses' else read_chat_events)(lines, cancel)

    pending = asyncio.create_task(request())
    try:
        while not pending.done():
            check_cancel(cancel)
            await asyncio.wait([pending], timeout=0.1)
        check_cancel(cancel)
        return await pending
    finally:
        if not pending.done():
            pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)


def reply(auth, character, history, model, cancel, reasoning_effort=None, service=None, memory=None,
          extra_instructions='', *, account_id=None):
    check_cancel(cancel)
    boundary = (memory or {}).get('context_after_id',0)
    if boundary:
        history = [row for row in history if row.get('id',0)>boundary]
    recent_history, timing = prepare_conversation(history)
    context = []
    system, context_info = build_context(character, history, memory, timing=timing)
    system += reply_expression_rules(recent_history)
    if extra_instructions:
        system += '\n' + extra_instructions
    # The local summary and cited facts bridge turns beyond this recent window.
    for row in recent_history[-30:]:
        content = row['text'] if row['role'] == 'user' else \
                        json.dumps({'ja': row['text'], 'zh': row['translation']}, ensure_ascii=False)
        if memory is not None and row['role']=='user' and 'id' in row:
            content = f'【消息ID:{row["id"]}】\n'+content
        context.append({'role':row['role'],'content':content})
    body = {'model': model, 'instructions': system,
            'input': context, 'store': False, 'stream': True}
    if service is not None:
        base = validate_service(service)
        body = {'model': model, 'messages': [{'role': 'system', 'content': system}] + context,
                'stream': True, **reasoning_fields(service['provider'], model, reasoning_effort)}
        if service['provider'] == 'qwen' and (model == 'qwen4-max' or model.startswith('qwen4-max-20')):
            # Chat history stores visible replies, so do not request preserved thinking.
            body['preserve_thinking'] = False
        text, actual_model = asyncio.run(stream_response(service['api_key'], body, cancel, base, 'chat'))
        check_cancel(cancel)
        return {**parse_reply(text), 'model': SERVICES[service['provider']]['name'] + ' / ' + (actual_model or model),
                'context':context_info}
    if reasoning_effort is not None:
        if reasoning_effort not in EFFORT_LABELS:
            raise ValueError('不支持的推理强度，请重新读取模型列表。')
        body['reasoning'] = {'effort': reasoning_effort}
    token = auth.access_token(account_id=account_id) if account_id is not None else auth.access_token()
    text, actual_model = asyncio.run(stream_response(token, body, cancel))
    check_cancel(cancel)
    return {**parse_reply(text), 'model': actual_model or model, 'context':context_info}
