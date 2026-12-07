"""Player display name and a separate pronunciation used only by speech."""
import json
import re

import core
from proper_names import names_for_speech


def player_profile():
    path = core.DATA / 'player.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'name':'你'}


def player_name():
    return player_profile().get('name','你')


def speech_text(text):
    """Return a pronunciation copy; never modify the displayed/stored reply."""
    text = names_for_speech(text)
    profile = player_profile()
    name, kana = profile.get('name','').strip(), profile.get('name_kana','').strip()
    if not name or not kana:
        return text
    names, readings = name.split(), kana.split()
    if len(names)==len(readings)==2:
        pattern = re.escape(names[0])+r'[\s・·]*'+re.escape(names[1])
        text = re.sub(pattern,lambda _:kana,text)
        text = text.replace(names[1],readings[1])
        # A surname with an honorific is a name; leave words like 北斗七星 alone.
        text = re.sub(re.escape(names[0])+r'(?=さん|くん|君|ちゃん|様|さま)',lambda _:readings[0],text)
        return text
    return text.replace(name,kana)
