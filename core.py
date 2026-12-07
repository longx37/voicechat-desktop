"""Local settings, role catalogue and durable chat history (no model imports)."""
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

APP = Path(__file__).resolve().parent
ROOT = APP.parent
DATA = APP / 'data'
def load_roles():
    path = DATA / "roles.json"
    if path.is_file():
        roles = json.loads(path.read_text(encoding="utf-8"))
        if roles:
            return roles
    return {"default": {"name": "角色", "style": "自然、体贴地交流。"}}


ROLES = load_roles()
VOICE_TONES = frozenset(('natural', 'gentle', 'concerned', 'shy', 'playful', 'serious',
                         'surprised', 'happy', 'angry', 'sad'))


def normalize_voice_tone(value):
    return value if isinstance(value, str) and value in VOICE_TONES else 'natural'


def voice_reference(voice, tone):
    candidate = voice.get('references', {}).get(normalize_voice_tone(tone))
    return candidate if candidate and Path(candidate).is_file() else voice['reference']


def speech_runtime():
    path = DATA / "speech-runtime.json"
    config = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return {key: ROOT / value for key, value in {"repo": "Irodori-TTS", **config}.items()}


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(temporary, path)


def load_settings():
    path = DATA / 'settings.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}


def voice_catalog():
    voices = []
    for role_id, role in ROLES.items():
        if not all(key in role for key in ('folder', 'run', 'reference')):
            continue
        folder = ROOT / role['folder']
        reference = folder / role.get('reference_dir', 'voice_original') / role['reference']
        references = {tone: str(ROOT / path) for tone, path in role.get('reference_presets', {}).items()
                      if tone in VOICE_TONES and tone != 'natural'}
        for adapter in sorted((folder / 'outputs' / role['run']).glob('checkpoint*')):
            if not (adapter / 'adapter_config.json').is_file():
                continue
            if not (adapter / 'adapter_model.safetensors').is_file() or not reference.is_file():
                continue
            voices.append({'role': role_id, 'name': role['name'] + ' · ' + adapter.name,
                           'adapter': str(adapter), 'reference': str(reference), 'references': references})
    return voices


def default_voice(voices, role_id):
    candidates = [v for v in voices if v['role'] == role_id]
    best = [v for v in candidates if 'best_val_loss_' in v['name']]
    if best:
        return min(best, key=lambda v: float(Path(v['adapter']).name.rsplit('_', 1)[1]))
    return candidates[0] if candidates else None


class History:
    def __init__(self, path=None):
        self.path = Path(path or DATA / 'history.sqlite3')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY, character TEXT NOT NULL, role TEXT NOT NULL,
                text TEXT NOT NULL, translation TEXT NOT NULL DEFAULT '',
                audio TEXT, voice TEXT, model TEXT,
                created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
            columns = {r[1] for r in db.execute('PRAGMA table_info(messages)')}
            for name, definition in (
                ('context_json', "TEXT NOT NULL DEFAULT ''"),
                ('voice_tone', "TEXT NOT NULL DEFAULT 'natural'"),
                ('awaiting_voice', 'INTEGER NOT NULL DEFAULT 0'),
            ):
                if name not in columns:
                    db.execute(f'ALTER TABLE messages ADD COLUMN {name} {definition}')
            db.execute('''CREATE TABLE IF NOT EXISTS character_memory (
                character TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
                source_id INTEGER, quote TEXT NOT NULL DEFAULT '',
                PRIMARY KEY(character,key))''')
            db.execute('''CREATE TABLE IF NOT EXISTS conversation_state (
                character TEXT PRIMARY KEY, summary TEXT NOT NULL DEFAULT '',
                through_id INTEGER NOT NULL DEFAULT 0, notes TEXT NOT NULL DEFAULT '')''')
            if 'context_after_id' not in {r[1] for r in db.execute('PRAGMA table_info(conversation_state)')}:
                db.execute('ALTER TABLE conversation_state ADD COLUMN context_after_id INTEGER NOT NULL DEFAULT 0')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def messages(self, character):
        with self.connect() as db:
            return [dict(r) for r in db.execute(
                'SELECT * FROM messages WHERE character=? ORDER BY id', (character,))]

    def add(self, character, role, text, translation='', audio=None, voice=None, model=None, context=None,
            voice_tone='natural', awaiting_voice=False):
        with self.connect() as db:
            cursor = db.execute('''INSERT INTO messages
                (character,role,text,translation,audio,voice,model,context_json,voice_tone,awaiting_voice)
                VALUES (?,?,?,?,?,?,?,?,?,?)''',
                (character, role, text, translation, audio, voice, model,
                 json.dumps(context,ensure_ascii=False) if context else '',
                 normalize_voice_tone(voice_tone), int(awaiting_voice)))
            return cursor.lastrowid

    def attach_audio(self, message_id, audio, voice=None):
        with self.connect() as db:
            db.execute('UPDATE messages SET audio=?, voice=COALESCE(?,voice), awaiting_voice=0 WHERE id=?',
                       (str(audio), voice, message_id))

    def release_pending_voice(self, message_id=None):
        with self.connect() as db:
            if message_id is None:
                db.execute('UPDATE messages SET awaiting_voice=0 WHERE awaiting_voice=1')
            else:
                db.execute('UPDATE messages SET awaiting_voice=0 WHERE id=?', (message_id,))

    def clear(self, character):
        with self.connect() as db:
            db.execute('DELETE FROM messages WHERE character=?', (character,))
        self.clear_memory(character,reset_context=True)

    def memory(self, character):
        with self.connect() as db:
            row = db.execute('SELECT * FROM conversation_state WHERE character=?',(character,)).fetchone()
            facts = [dict(r) for r in db.execute('''SELECT f.*, m.created AS source_created
                FROM character_memory f LEFT JOIN messages m ON m.id=f.source_id AND m.character=f.character
                WHERE f.character=? ORDER BY f.source_id DESC LIMIT 20''',(character,))]
            summary_row = db.execute('SELECT created FROM messages WHERE id=? AND character=?',
                                     (row['through_id'],character)).fetchone() if row else None
        return {**(dict(row) if row else {'summary':'','through_id':0,'notes':'','context_after_id':0}),
                'summary_created':summary_row['created'] if summary_row else None,'facts':facts}

    def save_notes(self, character, text):
        with self.connect() as db:
            db.execute('''INSERT INTO conversation_state(character,notes) VALUES (?,?)
                ON CONFLICT(character) DO UPDATE SET notes=excluded.notes''',(character,text[:2000]))

    def clear_memory(self, character, reset_context=False):
        with self.connect() as db:
            db.execute('DELETE FROM character_memory WHERE character=?',(character,))
            boundary = db.execute('SELECT COALESCE(MAX(id),0) FROM messages WHERE character=?',(character,)).fetchone()[0]
            db.execute('''INSERT INTO conversation_state(character) VALUES (?)
                ON CONFLICT(character) DO NOTHING''',(character,))
            db.execute("UPDATE conversation_state SET summary='',through_id=0 WHERE character=?",(character,))
            if reset_context:
                db.execute('UPDATE conversation_state SET context_after_id=? WHERE character=?',(boundary,character))

    def update_memory(self, character, update, rows):
        """Only accept facts with an exact quote from a real user message."""
        import re
        if not isinstance(update, dict):
            return
        with self.connect() as db:
            state = db.execute('SELECT context_after_id FROM conversation_state WHERE character=?',(character,)).fetchone()
            boundary = state[0] if state else 0
            rows = [r for r in rows if r.get('id',0)>boundary]
            users = {r['id']:r for r in rows if r['role']=='user'}
            known = {r['id'] for r in rows}
            facts = update.get('facts',[])
            for fact in facts[:6] if isinstance(facts,list) else []:
                if not isinstance(fact,dict):
                    continue
                key, value, quote = (fact.get(k) for k in ('key','value','quote'))
                source = users.get(fact.get('source_id')) if isinstance(fact.get('source_id'),int) else None
                if (not isinstance(key,str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,39}',key)
                        or not isinstance(value,str) or not 1<=len(value)<=200
                        or not isinstance(quote,str) or not 2<=len(quote)<=300
                        or not source or quote not in source['text']):
                    continue
                db.execute('''INSERT INTO character_memory(character,key,value,source_id,quote) VALUES (?,?,?,?,?)
                    ON CONFLICT(character,key) DO UPDATE SET value=excluded.value,
                    source_id=excluded.source_id,quote=excluded.quote''',(character,key,value,source['id'],quote))
            summary, ids = update.get('summary'), update.get('source_ids')
            if (isinstance(summary,str) and 0<len(summary)<=900 and isinstance(ids,list) and ids
                    and all(isinstance(i,int) and i in known for i in ids)):
                db.execute('''INSERT INTO conversation_state(character,summary,through_id) VALUES (?,?,?)
                    ON CONFLICT(character) DO UPDATE SET summary=excluded.summary,through_id=excluded.through_id''',
                    (character,summary,max(ids)))


def parse_reply(text):
    text = text.strip()
    if text.startswith('```'):
        text = text.split('\n', 1)[1].rsplit('```', 1)[0].strip()
    try:
        result = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError('AI 没有返回有效的双语回复，请重试。') from exc
    if not isinstance(result, dict) or any(
        not isinstance(result.get(k), str) or not result[k].strip() for k in ('ja', 'zh')
    ):
        raise ValueError('AI 回复缺少日语或中文翻译，请重试。')
    if len(result['ja']) > 350:
        raise ValueError('日语回复过长，请要求角色简短回复后重试。')
    reply = {k: result[k].strip() for k in ('ja', 'zh')}
    if isinstance(result.get('memory'),dict):
        reply['memory'] = result['memory']
    if 'voice_tone' in result:
        reply['voice_tone'] = normalize_voice_tone(result['voice_tone'])
    return reply


def instructions(character):
    role = ROLES[character]
    return (
        f"你扮演名叫{role['name']}的虚构角色，与用户进行轻松的日常聊天。{role['style']}"
        '用户通常用中文输入。用自然的日语回复，并给出准确的简体中文翻译。'
        '每次日语回复控制在1到3个短句、最多120个日文字符。不要输出动作描写、旁白或Markdown。'
        '只返回一个JSON对象，格式为 {"ja":"日语台词","zh":"中文翻译"}。'
    )
