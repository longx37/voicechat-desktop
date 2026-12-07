"""Local letters and relationship history, scoped by character and story stage."""

from datetime import date, timedelta
from functools import lru_cache
import json
import random
import re
import subprocess

STAGES = ('初识', '熟悉', '互相信赖', '恋人')
THRESHOLDS = (0, 250, 500, 800)
BEHAVIOR = {'attention': 3, 'meaningful': 8, 'boundary': -5, 'harm': -10}
SCHEMA = {
    'daily_letters': '''scope TEXT NOT NULL, day TEXT NOT NULL, ja TEXT NOT NULL, zh TEXT NOT NULL,
        title TEXT NOT NULL, episode INTEGER NOT NULL, opened INTEGER NOT NULL DEFAULT 0,
        continuation TEXT NOT NULL DEFAULT '', memory TEXT NOT NULL DEFAULT '', audio TEXT,
        PRIMARY KEY(scope,day)''',
    'bond_state': '''scope TEXT PRIMARY KEY, score INTEGER NOT NULL DEFAULT 100,
        stage INTEGER NOT NULL DEFAULT 0, growth INTEGER NOT NULL DEFAULT 1,
        discussed INTEGER NOT NULL DEFAULT 0, deferred INTEGER NOT NULL DEFAULT 0''',
    'bond_entries': '''scope TEXT NOT NULL, turn_id INTEGER NOT NULL, day TEXT NOT NULL,
        delta INTEGER NOT NULL, evidence TEXT NOT NULL, letter_day TEXT, kind TEXT NOT NULL,
        PRIMARY KEY(scope,turn_id)''',
}


def text_field(value, limit):
    return value.strip() if isinstance(value, str) and 0 < len(value.strip()) <= limit else ''


def citation(update, user):
    quote = text_field(update.get('quote'), 180) if isinstance(update, dict) else ''
    return quote if len(quote) >= 4 and quote in user else ''


def holiday(day, birthday):
    if day.strftime('%m-%d') == birthday:
        return '用户的生日'
    solar = {'01-01':'元旦', '02-14':'情人节', '03-14':'白色情人节', '10-31':'万圣节',
             '12-24':'圣诞时节', '12-25':'圣诞时节', '12-31':'跨年夜'}
    if name := solar.get(day.strftime('%m-%d')):
        return name
    return lunar_holiday(day)


@lru_cache(maxsize=32)
def lunar_holiday(day):
    if not 1901 <= day.year <= 2099:
        return None
    script = f"""
    $calendar=[Globalization.ChineseLunisolarCalendar]::new()
    $day=[datetime]::ParseExact('{day.isoformat()}','yyyy-MM-dd',[Globalization.CultureInfo]::InvariantCulture)
    $month=$calendar.GetMonth($day)
    $leap=$calendar.GetLeapMonth($calendar.GetYear($day))
    if ($leap -and $month -eq $leap) {{ exit }}
    if ($leap -and $month -gt $leap) {{ $month-- }}
    "$month-$($calendar.GetDayOfMonth($day))"
    """
    try:
        result = subprocess.run(['powershell.exe', '-NoProfile', '-Command', script],
                                capture_output=True, text=True, timeout=5, check=True,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError):
        return None
    return {'1-1':'春节','7-7':'七夕','8-15':'中秋'}.get(result.stdout.strip())


def next_stage(state):
    index = state['stage'] + 1
    return index if state['growth'] and index < len(STAGES) and state['score'] >= THRESHOLDS[index] else None


class Stories:
    def __init__(self, history):
        self.history = history

    def letter(self, scope, day):
        with self.history.connect() as db:
            row = db.execute('SELECT * FROM daily_letters WHERE scope=? AND day=?', (scope, day)).fetchone()
            return dict(row) if row else None

    def save_letter(self, scope, day, result, episode):
        title = text_field(result.get('title'), 32) or result['zh'][:24]
        if len(result['ja']) > 160 or len(result['zh']) > 320:
            raise ValueError('来信过长，请重新生成。')
        with self.history.connect() as db:
            db.execute('''INSERT OR IGNORE INTO daily_letters(scope,day,ja,zh,title,episode)
                          VALUES(?,?,?,?,?,?)''', (scope, day, result['ja'], result['zh'], title, episode))

    def open_letter(self, scope, day, job=None):
        with self.history.connect() as db:
            db.execute('UPDATE daily_letters SET opened=1 WHERE scope=? AND day=?', (scope, day))
            if job:
                self.history._save_speech_job(db, job)

    def letter_prompt(self, scope, day, birthday):
        previous = self.letter(scope, (day - timedelta(days=1)).isoformat())
        continuation = previous['continuation'] if previous and previous['episode'] < 3 else ''
        episode = previous['episode'] + 1 if continuation else 1
        with self.history.connect() as db:
            recent = [row['title'] for row in db.execute(
                'SELECT title FROM daily_letters WHERE scope=? AND day<? ORDER BY day DESC LIMIT 7',
                (scope, day.isoformat()))]
        inspiration = random.choice(('从具体小物件切入', '让小选择带来意外后果', '用未解决的问题作结',
                                     '让角色从意外发现说起', '写一件带点奇异色彩的遭遇'))
        reference = None
        if episode == 1 and random.randrange(6) == 0:
            reference = random.choice(('小偷家族：物件带出人物间照顾', '重启人生：小事后来出现意外结果',
                                       '夏目友人帐：奇遇落在朴素心愿', 'A Short Hike：路上偶遇使小事值得讲'))
        details = {'date': day.isoformat(), 'holiday': holiday(day,birthday), 'episode': episode,
                   'recent_titles': recent, 'continuation': continuation, 'hint': inspiration,
                   'reference': reference}
        prompt = (
            '这一请求请写今天角色主动发来的一封原创短来信。用自然日语 ja、准确简体中文 zh 和简短中文 title。'
            '日语一两句，尽量少于120字，带有一个具体的新鲜细节。尊重原作时间点和当前关系。'
            '题材不限于日常。用户与角色在不同世界，只能知道用户说过的近况。'
            '节日是可选背景。有作品参考时只借叙事方法，事件与台词独立创作。避开近期题目。'
            '仅在 continuation 有内容时延续昨天的事。第3集必须收尾。只返回所需 JSON。'
            + json.dumps(details, ensure_ascii=False)
        )
        return prompt, episode

    @staticmethod
    def state_in(db, scope):
        row = db.execute('SELECT * FROM bond_state WHERE scope=?', (scope,)).fetchone()
        return dict(row) if row else {'score':100, 'stage':0, 'growth':1, 'discussed':0, 'deferred':0}

    def state(self, scope):
        with self.history.connect() as db:
            return self.state_in(db, scope)

    def shared(self, scope):
        with self.history.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT day,title FROM daily_letters WHERE scope=? AND memory<>'' ORDER BY day DESC LIMIT 10",
                (scope,))]

    def preference(self, scope, key, value):
        if key not in ('growth', 'deferred'):
            raise ValueError('未知关系设置。')
        with self.history.connect() as db:
            db.execute('INSERT OR IGNORE INTO bond_state(scope) VALUES(?)', (scope,))
            db.execute(f'UPDATE bond_state SET {key}=? WHERE scope=?', (int(value),scope))

    def advance(self, scope):
        with self.history.connect() as db:
            state = self.state_in(db,scope)
            stage = next_stage(state)
            if stage is None or not state['discussed'] or state['deferred']:
                return False
            return db.execute('UPDATE bond_state SET stage=?,discussed=0,deferred=0 WHERE scope=? AND stage=?',
                              (stage,scope,state['stage'])).rowcount == 1

    def context(self, scope, letter, relationship):
        state = self.state(scope)
        parts = [f"本应用关系阶段为{STAGES[state['stage']]}。原作阶段、已知经历和称呼继续适用。",
                 '可附 bond 对象，给 kind、quote、reason。kind 为 attention/meaningful/boundary/harm/none。'
                 'quote 必须来自用户这一轮的逐字原话，至少四字。meaningful 或 boundary 必须另给历史 prior_quote。'
                 '具体坦诚分享、认真回应或关心可判 attention。兑现约定或化解误解可判 meaningful。'
                 '明知界限仍踩过才用 boundary，明确指向角色的羞辱或反复施压才用 harm。礼貌拒绝和普通寒暄用 none。']
        offered = next_stage(state)
        if relationship and offered is not None and not state['deferred']:
            parts.append(f'用户选择谈「{STAGES[offered]}」，实际讨论时可附 relationship_discussed=true。由用户在界面确认阶段。')
        if letter:
            parts.append('用户选择聊今天的来信。以下是已发送的内容：' +
                         json.dumps({'title':letter['title'],'zh':letter['zh'],'episode':letter['episode']},ensure_ascii=False) +
                         '只有一起聊出实际经过才附 event_memory，字段 summary、quote。允许续篇时可加 event_followup，字段相同。'
                         '双方确定结束可加 event_closed=true。quote 必须是用户这轮逐字原话。第3集结束。')
        return '\n'.join(parts)

    @classmethod
    def record(cls, db, scope, day, turn, result, earlier, letter, relationship):
        state = cls.state_in(db,scope)
        if relationship and result.get('relationship_discussed') is True and next_stage(state) is not None and not state['deferred']:
            db.execute('INSERT OR IGNORE INTO bond_state(scope) VALUES(?)', (scope,))
            db.execute('UPDATE bond_state SET discussed=1 WHERE scope=?', (scope,))
        user = turn['text']
        if letter and letter['day'] == day.isoformat():
            memory = result.get('event_memory')
            if citation(memory,user) and (summary := text_field(memory.get('summary'),240)):
                db.execute('UPDATE daily_letters SET memory=? WHERE scope=? AND day=?', (summary,scope,letter['day']))
            if letter['episode'] < 3:
                followup = result.get('event_followup')
                if result.get('event_closed') is True:
                    db.execute("UPDATE daily_letters SET continuation='' WHERE scope=? AND day=?", (scope,letter['day']))
                elif citation(followup,user) and (summary := text_field(followup.get('summary'),240)):
                    db.execute('UPDATE daily_letters SET continuation=? WHERE scope=? AND day=?', (summary,scope,letter['day']))
        if not state['growth']:
            return
        update = result.get('bond')
        kind = update.get('kind') if isinstance(update,dict) else 'familiarity'
        if kind == 'familiarity' and update is None:
            evidence = ''.join(c for c in user if c.isalnum())
            if len(evidence) < 12 or len(set(evidence)) < 7 or re.search('好感度|给我加分|增加好感|bond|affection points', user,re.I):
                return
            if db.execute("SELECT 1 FROM bond_entries WHERE scope=? AND day=? AND kind='familiarity'",
                          (scope,day.isoformat())).fetchone():
                return
            quote, base = user[:180], 1
        elif isinstance(kind,str) and kind in BEHAVIOR:
            quote, base = citation(update,user), BEHAVIOR[kind]
            if not quote or not text_field(update.get('reason'),80):
                return
            if kind in ('meaningful','boundary'):
                prior = text_field(update.get('prior_quote'),160)
                if len(prior) < 4 or not any(prior in row['text'] or prior in row['translation'] for row in earlier):
                    return
        else:
            return
        evidence = ''.join(c for c in quote.casefold() if c.isalnum())
        letter_day = letter['day'] if letter else None
        if len(evidence) < 4 or db.execute('''SELECT 1 FROM bond_entries WHERE scope=? AND
                (turn_id=? OR (day>=? AND evidence=?) OR (letter_day=? AND kind=?)) LIMIT 1''',
                (scope,turn['id'],(day-timedelta(days=7)).isoformat(),evidence,letter_day,kind)).fetchone():
            return
        positive = base > 0
        used = db.execute('SELECT COALESCE(SUM(ABS(delta)),0) FROM bond_entries WHERE scope=? AND day=? AND delta ' +
                          ('> 0' if positive else '< 0'), (scope,day.isoformat())).fetchone()[0]
        remaining = max(0,(25 if positive else 15)-used)
        score = max(0,min(1000,state['score'] + max(-remaining,min(remaining,base))))
        if score == state['score']:
            return
        db.execute('INSERT OR IGNORE INTO bond_state(scope) VALUES(?)', (scope,))
        db.execute('INSERT INTO bond_entries VALUES(?,?,?,?,?,?,?)',
                   (scope,turn['id'],day.isoformat(),score-state['score'],evidence,letter_day,kind))
        db.execute('UPDATE bond_state SET score=? WHERE scope=?', (score,scope))
