"""Local clock and dated context; SQLite CURRENT_TIMESTAMP values are UTC."""
from datetime import datetime, timezone
import re


def local_now():
    return datetime.now().astimezone()


def parse_timestamp(value):
    if not isinstance(value,str) or not value.strip():
        return None
    try:
        stamp=datetime.fromisoformat(value.strip().replace('Z','+00:00'))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def display_time(value, zone):
    stamp=parse_timestamp(value)
    return stamp.astimezone(zone).isoformat(timespec='seconds') if stamp else '时间未知'


def prepare_conversation(history, now=None):
    now=now or local_now()
    if now.tzinfo is None:
        raise ValueError('Conversation clock requires a timezone-aware time.')
    zone=now.tzinfo
    latest_user=next((i for i in range(len(history)-1,-1,-1) if history[i]['role']=='user'),None)
    prior=history[:latest_user] if latest_user is not None else history
    previous_user=next((r for r in reversed(prior) if r['role']=='user'),None)
    previous_chat=prior[-1] if prior else None
    previous=parse_timestamp(previous_chat.get('created')) if previous_chat else None
    user_time=parse_timestamp(previous_user.get('created')) if previous_user else None
    # Keep the boundary for the whole new session, so old turns cannot return
    # on its second request. Never delete any saved history.
    start=0
    last=None
    for i,row in enumerate(history):
        stamp=parse_timestamp(row.get('created'))
        if stamp and last and row['role']=='user':
            gap=(stamp-last).total_seconds()
            cross_day=stamp.astimezone(zone).date()!=last.astimezone(zone).date()
            if gap>=7200 or (cross_day and gap>=1800):
                start=i
        if stamp:
            last=stamp
    query=history[latest_user]['text'] if latest_user is not None else ''
    resume=bool(re.search(r'上次|接着(?:聊|说|讲)|继续|刚才|(?:昨天|之前|前天).{0,12}(?:聊|说|提|约)|'
                          r'还记得.{0,12}(?:聊|说|约)|さっき|この前|話の続き|続き',query))
    selected=history if resume else history[start:]
    hour=now.hour
    period='早晨' if 5<=hour<11 else '中午' if hour<14 and hour>=11 else \
           '下午' if 14<=hour<18 else '晚上' if 18<=hour<23 else '深夜/凌晨'
    info={'current_time':now.isoformat(timespec='seconds'),'timezone':str(zone),'day_period':period,
          'previous_message_time':display_time(previous_chat.get('created'),zone) if previous_chat else '无记录',
          'previous_user_time':display_time(previous_user.get('created'),zone) if previous_user else '无记录',
          'seconds_since_previous_message':max(0,int((now-previous).total_seconds())) if previous else None,
          'seconds_since_previous_user':max(0,int((now-user_time).total_seconds())) if user_time else None,
          'new_session':latest_user is not None and start==latest_user and start>0,
          'session_start_id':history[start].get('id') if history else None,
          'continuation_requested':resume,
          'older_messages_omitted':0 if resume else start,
          'message_times':[{'id':r.get('id'),'role':r['role'],'time':display_time(r.get('created'),zone)}
                           for r in selected[-30:] if r.get('created')]}
    return selected,info


def time_instructions(info):
    import json
    return ('\n当前真实时间与聊天间隔（由软件提供；不是游戏剧情日期）：\n'
            +json.dumps(info,ensure_ascii=False)+'''
时间理解规则：
- 日期、钟点及早晨/中午/下午/晚上以 current_time 的设备本地时间为参考；消息时间含UTC偏移，时间未知的旧消息不得猜测发生日期。
- seconds_since_previous_message 是距离上次聊天消息的秒数，不等于用户实际离线时长。new_session 为 true 时，默认把用户当作隔了一段时间重新来聊天；older_messages_omitted 表示旧轮次未直接带入。
- 新消息优先。用户没有明确续谈时，不要求接上旧话题，不把上次吃早餐、正在洗澡、准备睡觉、正在上班或当时的情绪沿用为现在的状态。连续聊天中也要随时间更新判断。
- 当前中午用户泛泛说“吃点什么”，可以自然从午餐角度回应，但不能断言他一定在吃午餐或已经吃过早餐；用户明确说早餐、刚起床、夜班、其他时区等时，以他的说明为准。
- 根据时段提出开放的建议；具体口味、习惯和行程只以用户明确说过的内容为依据，建议本身不代表已知偏好。例如只知道喜欢热红茶，就只沿用这项喜好，不另行推定其他食物或口味偏好。
- 长期偏好、身份和明确约定可以保留。几天前“正在吃早餐”仅是当时经历；不能变成每天吃同一早餐或此刻仍在吃。带日期的安排要核对是否已过期，不自动顺延为今天。
- 用户明确说“继续上次”“昨天说的”等可以续谈，旧消息也仍是过去发生的内容，不把当时状态搬到现在。缺少可靠细节时自然确认，不编造。
- 可以在久别时自然问候，但不要每轮报时、计算离开多久、强行问候或责怪用户没上线。不能声称知道用户没有说出的离线经历。
- 真实时间流逝不会自动推进原作剧情、学年或恋爱关系；保持当前阶段，变化以实际聊天为据。
- message_times 按实际发送消息的顺序排列，其中编号与用户消息的【消息ID】对应。时间标签仅用于理解，不写进角色台词或翻译；仍只返回规定的JSON对象。
''')
