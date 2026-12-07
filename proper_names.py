"""Cited character names: kanji for display, kana only for speech input."""
import json
import re
from functools import lru_cache
from pathlib import Path
import core


def character_names():
    path = core.APP/'characters/names.json'
    return _load_names(str(path),path.stat().st_mtime_ns) if path.exists() else []


@lru_cache(maxsize=2)
def _load_names(path,modified):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def name_tags(text):
    normalized=re.sub(r'[\s・·]','',text).lower()
    result=[]
    for person in character_names():
        aliases=[person['name'],*person.get('aliases',{})]
        # Short readings such as れい/さら are also parts of きれい/さらに.
        if len(person['kana'].replace(' ',''))>=5:
            aliases.append(person['kana'])
        matched=False
        for alias in aliases:
            key=re.sub(r'[\s・·]','',alias).lower()
            if not key:
                continue
            if re.search(r'[\u3400-\u9fff]',key) and len(key)>1:
                matched=key in normalized
            else:
                matched=bool(re.search(re.escape(key)+r'(?=さん|ちゃん|くん|君|様|さま|[、。！？!?「」『』]|[はもがをにと]|$)',normalized))
            if matched:break
        latin=person['romaji'].lower().split()
        if matched or any(re.search(r'(?<![a-z])'+re.escape(word)+r'(?![a-z])',text.lower()) for word in [person['romaji'].lower(),latin[-1]]):
            result.append('person_'+person['id'])
    return result


def names_for_speech(text):
    readings = {}
    for person in character_names():
        readings.update(person.get('aliases',{}))
        readings[person['name']] = person['kana']
        readings[person['name'].replace(' ','')] = person['kana'].replace(' ','')
    if not readings:
        return text
    patterns = []
    normalized = {re.sub(r'[\s・·]','',key):value for key,value in readings.items()}
    for name in sorted(readings,key=len,reverse=True):
        pattern = re.escape(name).replace(r'\ ',r'[\s・·]*')
        # A one-kanji given name needs a name-like ending, not 玲瓏 or 聖なる.
        if len(name)==1:
            pattern += r'(?=さん|ちゃん|君|様|くん|さま|[、。！？!?「」『』]|[はもがをにと]|$)'
        patterns.append(pattern)
    return re.sub('|'.join(patterns),lambda match:normalized[re.sub(r'[\s・·]','',match.group())],text)
