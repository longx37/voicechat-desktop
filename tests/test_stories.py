import json
import os
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTabWidget

import app
import core
import ui
from appearance import Appearance
from stories import Stories, holiday


class StoryTest(unittest.TestCase):
    def test_calendar_and_daily_cache_with_three_episode_limit(self):
        today = date(2026, 2, 17)
        self.assertEqual(holiday(today,''), '春节')
        self.assertEqual(holiday(today,'02-17'), '用户的生日')
        self.assertEqual(holiday(date(2026,12,25),''), '圣诞时节')
        with TemporaryDirectory() as folder:
            history = core.History(Path(folder) / 'test.sqlite3')
            stories = Stories(history)
            scope = 'demo:stage'
            result = {'ja':'お手紙です。','zh':'来信。','title':'发现'}
            stories.save_letter(scope, today.isoformat(), result, 1)
            stories.save_letter(scope, today.isoformat(), {**result,'title':'重复'}, 1)
            self.assertEqual(stories.letter(scope,today.isoformat())['title'],'发现')
            letter = stories.letter(scope,today.isoformat())
            with history.connect() as db:
                Stories.record(db,scope,today,{'id':1,'text':'我想知道下一次的结果'},{
                    'event_memory':{'summary':'聊过了','quote':'下一次的结果'},
                    'event_followup':{'summary':'继续找','quote':'下一次的结果'},
                    'bond':{'kind':'none'}},[],letter,False)
            self.assertEqual(stories.shared(scope),[{'day':today.isoformat(),'title':'发现'}])
            tomorrow = today + timedelta(days=1)
            self.assertEqual(stories.letter_prompt(scope,tomorrow,'')[1],2)
            stories.save_letter(scope,tomorrow.isoformat(),result,3)
            with history.connect() as db:
                db.execute("UPDATE daily_letters SET continuation='should not continue' WHERE episode=3")
            self.assertEqual(stories.letter_prompt(scope,tomorrow+timedelta(days=1),'')[1],1)

    def test_bond_counts_exact_evidence_once_and_requires_confirmation(self):
        with TemporaryDirectory() as folder:
            history = core.History(Path(folder) / 'test.sqlite3')
            stories = Stories(history)
            scope = 'demo:stage'
            today = date(2026, 12, 7)
            with history.connect() as db:
                db.execute('INSERT INTO bond_state(scope,score) VALUES(?,249)',(scope,))
                update = {'bond':{'kind':'attention','quote':'今天做了蛋糕','reason':'分享了今日经历'}}
                for number in (1,2):
                    Stories.record(db,scope,today,{'id':number,'text':'我今天做了蛋糕'},update,[],None,False)
                Stories.record(db,scope,today,{'id':3,'text':'好呀'},update,[],None,False)
            self.assertEqual(stories.state(scope)['score'],252)
            self.assertFalse(stories.advance(scope))
            with history.connect() as db:
                Stories.record(db,scope,today,{'id':4,'text':'我们聊聊关系'},{
                    'bond':{'kind':'none'},'relationship_discussed':True},[],None,True)
            self.assertTrue(stories.advance(scope))
            self.assertEqual(stories.state(scope)['stage'],1)
            self.assertEqual(stories.state('demo:earlier')['score'],100)

    def test_scene_uses_local_wardrobe_and_explicit_acceptance(self):
        with TemporaryDirectory() as folder:
            assets=Path(folder)
            scene=assets/'scene'
            scene.mkdir()
            (scene/'portrait.png').touch()
            (scene/'happy.png').touch()
            catalog={'actors':{'demo':{'outfits':{
                'daily':{'name':'平常衣服','category':'daily_cool','sprites':{'1-a':'scene/portrait.png','1-g':'scene/happy.png'}},
                'work':{'name':'工作服','category':'work','sprites':{'1-a':'scene/portrait.png'}},
                'special':{'special':True}},'expressions':[
                    {'code':'a','name':'日常'}, {'code':'g','name':'笑容'}, {'code':'z','name':'排除项'}]}}}
            (scene/'catalog.json').write_text(json.dumps(catalog,ensure_ascii=False),encoding='utf-8')
            art=Appearance(assets,assets/'missing.json')
            self.assertEqual(art.portrait('demo',''),scene/'portrait.png')
            self.assertEqual(art.expression_options('demo'), {'a':'日常','g':'笑容'})
            self.assertEqual(art.portrait('demo','daily','g'), scene/'happy.png')
            self.assertEqual(art.portrait('demo','work','g'), scene/'portrait.png')
            self.assertNotIn('special',art.options('demo'))
            result={'ja':'着替えるね。','zh':'好呀，我去换。','visual':{'outfit':{
                'id':'work','request_quote':'换上工作服','consent_quote':'好呀','agreed':True}}}
            art.apply('demo','如果换上工作服会怎样？',result)
            self.assertEqual(art.pick('demo',''),'daily')
            art.apply('demo','请换上工作服。',result)
            self.assertEqual(art.pick('demo',''),'work')
            self.assertEqual(art.pick('demo','daily'),'daily')
            self.assertIsNone(art.asset('../outside.png'))


class StoryInterfaceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def test_unread_letter_arrives_once_and_queues_voice_on_accept(self):
        with TemporaryDirectory() as folder:
            data = Path(folder)
            with patch('core.DATA',data), patch('app.DATA',data), patch('auth.DATA',data):
                window = app.Window()
                try:
                    window.show()
                    key = (window.story_scope(), date.today().isoformat())
                    window.stories.save_letter(*key, {'ja':'お手紙です。','zh':'有一封信。'}, 1)
                    self.assertTrue(window.maybe_show_letter())
                    self.assertEqual(window.letter_arrival.key, key)
                    self.assertIn('有一封信', window.transcript.toPlainText())
                    self.assertFalse(window.today_letter()['opened'])
                    self.assertFalse(window.maybe_show_letter())
                    with patch.object(window, 'selected_voice', return_value={
                            'adapter':'fixture', 'reference':'test.wav'}), patch.object(window, 'start_speech') as start:
                        QTest.mouseClick(window.letter_arrival, Qt.MouseButton.LeftButton)
                        start.assert_called_once()
                    self.assertEqual(window.history.pending_speech_job()['letter_key'], list(key))
                    self.assertFalse(window.letter_arrival.isVisible())
                    self.assertTrue(window.today_letter()['opened'])
                    self.assertEqual(window.story_topic, (*key, 'letter'))
                    self.assertTrue(window.letter_page.isVisible())
                    self.assertFalse(window.play_view.isVisible())
                    self.assertIn('有一封信', window.letter_translation.text())
                    self.assertIn('有一封信', window.transcript.toPlainText())
                finally:
                    window.close()

    def test_scene_only_mouse_and_space_preserve_draft(self):
        with TemporaryDirectory() as folder:
            data = Path(folder)
            with patch('core.DATA',data), patch('app.DATA',data), patch('auth.DATA',data):
                window = app.Window()
                try:
                    window.show()
                    root = window.centralWidget()
                    window.input.setFocus()
                    QTest.keyClicks(window.input, 'draft with space')
                    self.assertTrue(window.play_view.isVisible())
                    QTest.mouseClick(root, Qt.MouseButton.RightButton)
                    self.assertFalse(window.play_view.isVisible())
                    QTest.mouseClick(root, Qt.MouseButton.LeftButton)
                    self.assertTrue(window.play_view.isVisible())
                    QTest.keyClick(root, Qt.Key.Key_Space)
                    self.assertFalse(window.play_view.isVisible())
                    QTest.mouseClick(root, Qt.MouseButton.LeftButton)
                    self.assertEqual(window.input.toPlainText(), 'draft with space')
                finally:
                    window.close()

    def test_daily_letter_overlay_and_settings_tabs(self):
        with TemporaryDirectory() as folder:
            data = Path(folder)
            role = {'default':{'name':'角色','style':'自然交流。'}}
            reply = {'ja':'お手紙です。','zh':'有一封信。','title':'新发现','model':'fixture'}
            with patch('core.DATA',data),patch('app.DATA',data),patch('auth.DATA',data), \
                 patch.dict(core.ROLES,role,clear=True),patch('auth.Auth.account',return_value={}), \
                 patch('chat.reply',return_value=reply) as request:
                window=app.Window()
                try:
                    window.models.addItem('Fixture','fixture')
                    window.provider.setCurrentIndex(window.provider.findData('qwen'))
                    with patch.object(window.services,'get',return_value={'api_key':'test-key'}):
                        ui.show_letter(window)
                        window.request_letter()
                        timeout=time.monotonic()+8
                        while window.letter_task and time.monotonic()<timeout:
                            QTest.qWait(10)
                        self.assertFalse(window.busy,window.status.text())
                        self.assertFalse(window.today_letter()['opened'])
                        self.assertIn('お手紙',window.letter_body.text())
                        self.assertIn(window.today_letter()['day'],window.letter_meta.text())
                        window.open_or_play_letter()
                        self.assertIn('有一封信',window.letter_translation.text())
                        window.request_letter()
                        request.assert_called_once()
                        window.choose_story_topic('letter')
                        self.assertEqual(window.story_topic[-1],'letter')
                    self.assertEqual(window.settings_page.findChild(QTabWidget).count(),5)
                    ui.show_bond(window)
                    self.assertEqual(window.bond_score.value(),100)
                finally:
                    window.close()

    def test_automatic_letter_does_not_block_chat(self):
        with TemporaryDirectory() as folder:
            data = Path(folder)
            started, release = Event(), Event()

            def reply(*args, **kwargs):
                started.set()
                release.wait(3)
                return {'ja':'手紙です。','zh':'有一封信。','model':'fixture'}

            with patch('core.DATA',data),patch('app.DATA',data),patch('auth.DATA',data), \
                 patch('chat.reply',side_effect=reply) as request:
                window = app.Window()
                try:
                    window.show()
                    window.provider.setCurrentIndex(window.provider.findData('qwen'))
                    with patch.object(window.services,'get',return_value={'api_key':'test-key'}):
                        window.settings['auto_letter'] = True
                        window.check_daily_letter()
                        self.assertTrue(started.wait(2))
                        self.assertTrue(window.send.isEnabled())
                        self.assertFalse(window.busy)
                        window.check_daily_letter()
                        request.assert_called_once()
                finally:
                    release.set()
                    timeout = time.monotonic() + 3
                    while window.letter_task and time.monotonic() < timeout:
                        QTest.qWait(10)
                    window.close()
