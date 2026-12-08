"""Read an optional local scene catalog and choose visual-only assets."""

from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import random
import re

EMOTIONS = {'happy':'g','shy':'k','surprised':'d','worried':'c','sad':'f','angry':'b',
            'awkward':'j','crying':'v','affectionate':'l','wink':'s','proud':'m','serious':'t'}
SCENES = {'home':'loungewear','sleep':'sleepwear','work':'work','swimming':'swimwear',
          'festival':'festival','christmas':'christmas'}


class Appearance:
    def __init__(self, assets, local_config):
        config = Path(local_config)
        catalog = Path(assets) / 'scene' / 'catalog.json'
        try:
            if config.is_file():
                catalog = Path(json.loads(config.read_text(encoding='utf-8'))['catalog'])
            self.catalog = json.loads(catalog.read_text(encoding='utf-8'))
        except (OSError, KeyError, TypeError, ValueError):
            self.catalog = {}
        self.assets = catalog.resolve().parent.parent
        self.backgrounds = [path for value in self.catalog.get('backgrounds', []) if (path := self.asset(value))]
        self.background = random.choice(self.backgrounds) if self.backgrounds else None
        self.day = date.today()
        self.visual = {}

    def asset(self, value):
        if not isinstance(value,str) or not value:
            return None
        path = (self.assets / value).resolve()
        return path if path.is_relative_to(self.assets) and path.is_file() else None

    def wardrobe(self, character):
        actor = self.catalog.get('actors', {}).get(character, {})
        return {key: item for key,item in actor.get('outfits',{}).items() if not item.get('special')}

    def options(self, character):
        labels = {}
        for key, item in self.wardrobe(character).items():
            label = re.sub(r'^(?:《[^》]+》\s*)|\s+[A-Z]$', '', item.get('name',key).strip())
            labels[key] = label
        return labels

    def expression_options(self, character):
        actor = self.catalog.get('actors', {}).get(character, {})
        available = {key[2:] for outfit in self.wardrobe(character).values()
                     for key in outfit.get('sprites', {}) if key.startswith('1-')}
        return {item['code']: item['name'] for item in actor.get('expressions', [])
                if isinstance(item, dict) and isinstance(item.get('code'), str)
                and item['code'] != 'z' and item['code'] in available and isinstance(item.get('name'), str)}

    def pick(self, character, selected):
        outfits = self.wardrobe(character)
        if selected in outfits:
            return selected
        scene, _, requested = self.visual.get(character, ('daily','a',''))
        if requested in outfits:
            return requested
        warm = self.day.month in range(6,10)
        category = SCENES.get(scene, 'daily_warm' if warm else 'daily_cool')
        if scene == 'school':
            category = 'school_warm' if warm else 'school_winter'
        elif scene == 'outdoors' and self.day.month in (12,1,2):
            category = 'coat'
        candidates = sorted(k for k,v in outfits.items() if v.get('category') == category)
        if not candidates:
            candidates = sorted(k for k,v in outfits.items() if v.get('category') == 'daily_cool')
        candidates = candidates or sorted(outfits)
        salt = int.from_bytes(sha256(f'{character}:{category}'.encode()).digest()[:4], 'big')
        return candidates[(self.day.toordinal()+salt) % len(candidates)] if candidates else None

    def portrait(self, character, selected, expression=''):
        if self.day != date.today():
            self.day = date.today()
            self.visual.clear()
        outfit = self.wardrobe(character).get(self.pick(character,selected), {})
        sprites = outfit.get('sprites', {})
        emotion = expression or self.visual.get(character, ('daily','a',''))[1]
        return self.asset(sprites.get(f'1-{emotion}')) or self.asset(sprites.get('1-a')) or self.asset(sprites.get('neutral'))

    def context(self, character):
        options = self.options(character)
        if not options:
            return ''
        return (
            '可附 visual 对象描述显示效果。emotion 用 neutral/happy/shy/surprised/worried/sad/angry/awkward/crying/affectionate/wink/proud/serious。'
            'scene 用 keep/daily/school/outdoors/home/sleep/swimming/festival/christmas/work，'
            '仅当用户明确确认此刻已进入新场景才写 scene_changed=true。'
            '用户明确要求换衣且角色现在同意时，可附 visual.outfit，字段 id、agreed=true、'
            'request_quote（本轮明确请求原话）、consent_quote（当轮答应换衣的原话）。'
            '若衣服指代不明请问清楚。服装列表：' + json.dumps(options,ensure_ascii=False)
        )

    def apply(self, character, user, result):
        visual = result.get('visual',{})
        scene, _, outfit = self.visual.get(character, ('daily','a',''))
        candidate = visual.get('scene')
        if (visual.get('scene_changed') is True and isinstance(candidate,str)
                and candidate in (*SCENES,'school','daily','outdoors')
                and re.search(r'现在|此刻|正在|已经|到家了|回家了|到了|今は|今から',user)
                and not re.search(r'假如|假设|如果|以前|明天|没去|不在|不是|もし',user)):
            if candidate != scene:
                scene, outfit = candidate, ''
        change = visual.get('outfit')
        if isinstance(change,dict) and change.get('agreed') is True:
            key, quote, consent = (change.get(k) for k in ('id','request_quote','consent_quote'))
            if (all(isinstance(value,str) and value.strip() for value in (key,quote,consent))
                    and key in self.wardrobe(character) and quote in user
                    and re.search(r'换|穿|戴|着て|着替',quote)
                    and not re.search(r'别换|不要|不许|别穿|如果|以后|明天|不必|不用|假如',user)
                    and any(consent in result.get(field,'') for field in ('ja','zh'))
                    and re.search(r'可以|当然|好[啊呀吧的]|这就|我去换|いいよ|わかった|着替える',consent)
                    and not re.search(r'不可以|不行|改天|以后再|だめ|無理|着替えない',result['ja'] + result['zh'])):
                outfit = key
        emotion = visual.get('emotion')
        self.visual[character] = (scene, EMOTIONS.get(emotion,'a') if isinstance(emotion,str) else 'a', outfit)
