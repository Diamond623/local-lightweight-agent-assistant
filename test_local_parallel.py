"""Regression tests for local observations while inference is occupied."""
from pathlib import Path
from unittest.mock import Mock, patch
import threading
import tempfile
import unittest
import app
import generation
import mac_weather
import system_info
import weather


class LocalTurns(unittest.TestCase):
    def test_disconnect_does_not_rewrite_completed_project(self):
        with app.database() as db:
            app.projects.setup(db)
            sid=app.create_session(db,'工作','work')
        handler=Mock()
        def write(data):
            if b'"type": "result"' in data:
                raise BrokenPipeError()
        handler.wfile.write.side_effect=write
        with patch.object(app.projects,'prepare_task',return_value={'id':1}), \
             patch.object(app.projects,'finish') as finish, \
             patch.object(app,'chat',return_value={'answer':'完成','agent_trace':{'status':'ready'}}):
            app.Handler.chat_request(handler,dict(session=sid,mode='gemma',agent=True,work_mode=True,
                                                 stream=True,text='更新项目文件'))
        self.assertEqual([call.args[2] for call in finish.call_args_list],['answered'])

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data=patch.object(app,'DATA',Path(tmp.name))
        data.start()
        self.addCleanup(data.stop)
        with app.database() as db:
            self.sid=app.create_session(db,'新对话')
            self.other=app.create_session(db,'新对话')

    def ask(self,text,sid=None):
        handler=Mock()
        app.Handler.chat_request(handler,dict(session=sid or self.sid,mode='qwen27b',agent=True,desktop=True,
                                              online=True,text=text,request='test-local'))
        return handler.reply.call_args.args[0]

    def test_clock_weather_and_system_not_queued_or_releasing_model(self):
        def forbidden(*a,**kw):self.fail('model or search path called')
        with patch.object(app,'wait_for_chat_slot',forbidden),patch.object(app,'search_web',forbidden), \
             patch.object(app,'model_info',forbidden),patch.object(mac_weather,'answer',return_value=('9℃','系统天气')), \
             patch.object(system_info,'collect',return_value={'sampled_at':'now','values':{},'unavailable':[]}):
            with app.CHAT_LOCK:
                for q,route in [('今天星期几','clock'),('现在冷吗','mac_weather'),('那电池呢','system')]:
                    self.assertEqual(self.ask(q)['route'],route)
                    self.assertTrue(app.CHAT_LOCK.locked())
        self.assertNotIn(app.chat_key(self.sid),app.ACTIVE_CHAT)

    def test_unconfirmed_ellipsis_still_needs_admission(self):
        with patch.object(app,'wait_for_chat_slot',side_effect=generation.Cancelled('queued')) as wait:
            for q in ('东八区','那你呢','三角形内角和多少度','帮我写天气预报代码'):
                with self.assertRaisesRegex(generation.Cancelled,'queued'):
                    self.ask(q)
            self.assertEqual(wait.call_count,4)

    def test_slow_weather_does_not_block_model_and_stop_does_not_save(self):
        ready,release=threading.Event(),threading.Event()
        errors=[]
        def slow(*a,**kw):
            ready.set()
            release.wait(5)
            return 'cancelled answer',''
        def worker():
            try:self.ask('现在冷吗')
            except Exception as exc:errors.append(exc)
        with patch.object(mac_weather,'answer',side_effect=slow):
            thread=threading.Thread(target=worker)
            thread.start()
            try:
                self.assertTrue(ready.wait(2))
                self.assertFalse(app.CHAT_LOCK.locked())
                with self.assertRaisesRegex(RuntimeError,'正在处理'):
                    self.ask('现在几点')
                self.assertEqual(self.ask('现在几点',self.other)['route'],'clock')
                with app.ACTIVE_LOCK:
                    app.ACTIVE_CHAT[app.chat_key(self.sid)].stop.set()
            finally:
                release.set()
                thread.join(3)
        self.assertEqual(len(errors),1)
        self.assertIsInstance(errors[0],generation.Cancelled)
        with app.database() as db:
            self.assertEqual(db.execute('select count(*) from messages where session_id=?',(self.sid,)).fetchone()[0],0)

    def test_forecast_missing_hour_cannot_shift_later_readings(self):
        import datetime
        self.assertEqual(mac_weather._series('4°C\n未知\n10°C'),[])
        self.assertEqual(mac_weather._probabilities('1\n20\n50'),[1,20,50])
        self.assertEqual(mac_weather._probabilities('0.05\n1'),[5,100])
        point=datetime.datetime(2026,12,23,10)
        text='Aurora Weather v1\n[hourly]\n'+'6°C\n'*25+'[high]\n12°C\n13°C\n[low]\n2°C\n4°C'
        answer=mac_weather._shortcut_answer(weather.local_request('明晚冷吗'),text,point)
        self.assertIn('全天预报',answer)
        self.assertIn('13℃',answer)
        self.assertNotIn('外套',answer)

    def test_weather_topic_changes_and_followups(self):
        previous=[dict(role='user',content='广州明天天气怎么样')]
        for q in ('要带伞吗','带不带伞','需要带把伞吗'):
            request=weather.local_request(q,previous)
            self.assertEqual((request['city'],request['day'],request['rain']),('广州',1,True))
        self.assertIsNone(weather.local_request('我这现在多少度',previous)['city'])
        for q in ('那电池呢','磁盘呢','三角形内角和多少度','现在显卡温度多少度','近视多少度'):
            self.assertIsNone(weather.local_request(q,previous))
        self.assertEqual(system_info.direct_topics('我电脑里有什么文件'),())
        self.assertEqual(system_info.direct_topics('我电脑还剩多少空间'),('disk',))
