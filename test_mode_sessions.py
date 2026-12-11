import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import app
import auth
import daily_briefing
import scheduled_tasks


class ModeSessionsTests(unittest.TestCase):
    def test_deleted_memory_source_cannot_point_to_a_new_message(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app,'DATA',Path(folder)):
            with app.database() as db:
                sid=app.create_session(db,'old')
                source=app.store_message(db,sid,'user','我叫小林。')
                app.auto_memory.apply(db,source,'我叫小林。',app.auto_memory.rules('我叫小林。'))
                db.execute('DELETE FROM messages WHERE session_id=?',(sid,))
                db.execute('DELETE FROM sessions WHERE id=?',(sid,))
            with app.database() as db:
                sid=app.create_session(db,'replacement')
                current=app.store_message(db,sid,'user','新的问题')
                self.assertGreater(current,source)
                link=db.execute('''SELECT messages.session_id FROM memories
                    LEFT JOIN messages ON messages.id=memories.source_message_id
                    WHERE memories.source_message_id=?''',(source,)).fetchone()
                self.assertIsNotNone(link)
                self.assertIsNone(link[0])

    def test_new_sessions_skip_retired_ids_across_entry_points_and_concurrent_creates(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app, 'DATA', Path(folder)):
            # Old result links may outlive the largest conversation in a legacy database.
            with closing(sqlite3.connect(Path(folder)/'memory.sqlite3')) as db, db:
                db.execute('CREATE TABLE briefing_runs(day TEXT PRIMARY KEY,session_id INTEGER)')
                db.execute("INSERT INTO briefing_runs VALUES('old-run',42)")
            with app.database() as db:
                first=app.create_session(db,'first')
                self.assertGreater(first,42)
                db.execute('DELETE FROM sessions WHERE id=?',(first,))
            reminder=scheduled_tasks.reminder({'name':'测试','prompt':'测试提醒'}, 'new-run', '2026-01-01')
            self.assertGreater(reminder,first)
            with app.database() as db:
                db.execute('DELETE FROM sessions WHERE id=?',(reminder,))
            answer={'choices':[{'message':{'content':'测试摘要'},'finish_reason':'stop'}]}
            with patch.object(app,'model_info',return_value='fixture'), patch('generation.completion',return_value=answer):
                briefing=daily_briefing.produce('2026-01-02','测试',online=False)
            self.assertGreater(briefing,reminder)
            with app.database() as db:
                db.execute('DELETE FROM sessions WHERE id=?',(briefing,))
            def create(_):
                with app.database() as db:
                    return app.create_session(db,'concurrent')
            with ThreadPoolExecutor(max_workers=4) as workers:
                ids=list(workers.map(create,range(8)))
            self.assertEqual(sorted(ids),list(range(briefing+1,briefing+9)))

    def test_history_and_summaries_stay_in_mode_while_profile_notes_are_shared(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app, 'DATA', Path(folder)), app.database() as db:
            sid = {}
            for mode in ('chat', 'work'):
                sid[mode] = db.execute('INSERT INTO sessions(conversation_mode) VALUES(?)', (mode,)).lastrowid
                for kind, table in [('message', 'messages'), ('summary', 'summaries')]:
                    content = f'天文观测记录 {mode} {kind}'
                    source = db.execute(f'INSERT INTO {table}(content,session_id) VALUES(?,?)',
                                        (content,sid[mode])).lastrowid
                    app.memory_engine.index(db,kind,source,sid[mode],content)
            app.auto_memory.manual(db,'我希望用中文讨论天文观测')
            for mode, other in [('chat','work'), ('work','chat')]:
                rows = app.memory_engine.recall(db,'天文观测',sid[mode])
                self.assertEqual({r['kind'] for r in rows}, {'message','summary','note'})
                self.assertNotIn(sid[other], [r['session_id'] for r in rows])

    def test_legacy_sessions_migrate_and_http_lists_stay_separate(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app, 'DATA', Path(folder)):
            # Simulate the previous database schema.
            with closing(sqlite3.connect(Path(folder) / 'memory.sqlite3')) as db, db:
                db.execute('CREATE TABLE sessions(id INTEGER PRIMARY KEY,title TEXT,created TEXT)')
                db.execute("INSERT INTO sessions VALUES(1,'已有聊天','2026-01-01')")
            token = auth.CURRENT.set(None)
            with app.database() as db:
                self.assertEqual(db.execute('SELECT conversation_mode FROM sessions WHERE id=1').fetchone()[0], 'chat')
            server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            cookie = ''
            def post(action, data=None):
                request = urllib.request.Request(
                    f'http://127.0.0.1:{server.server_port}/api/{action}',
                    json.dumps(data or {}).encode(),
                    headers={'Content-Type': 'application/json', 'X-Local-Token': app.TOKEN, 'Cookie': cookie})
                with urllib.request.urlopen(request) as response:
                    return json.load(response), response.headers.get('Set-Cookie')
            try:
                _, cookie = post('auth/register', {'username': 'fixture', 'display_name': '测试', 'password': 'test-password-12345'})
                chat = post('new')[0]['id']
                work = post('new', {'conversation_mode': 'work'})[0]['id']
                self.assertEqual([r['id'] for r in post('sessions')[0]], [chat, 1])
                self.assertEqual([r['id'] for r in post('sessions', {'conversation_mode': 'work'})[0]], [work])
                post('active-session', {'session': chat})
                post('active-session', {'session': work, 'conversation_mode': 'work'})
                self.assertEqual(post('active-session')[0]['session'], chat)
                self.assertEqual(post('active-session', {'conversation_mode': 'work'})[0]['session'], work)
                with self.assertRaises(urllib.error.HTTPError) as error:
                    post('messages', {'session': chat, 'conversation_mode': 'work'})
                self.assertEqual(error.exception.code, 400)
                self.assertIs(post('info')[0]['session_modes'],True)
                post('chat', {'session':work,'work_mode':True,'text':'现在几点','mode':'gemma'})
                original=post('messages', {'session':work,'conversation_mode':'work'})[0]
                self.assertEqual([m['role'] for m in original], ['user','assistant'])
                pid=post('projects', {'action':'create','name':'测试项目'})[0]['id']
                post('projects', {'action':'bind','project':pid,'session':work,'conversation_mode':'work'})
                for action, fields in [
                    ('chat', {'stream':True,'work_mode':False,'text':'现在几点','mode':'gemma','agent':True}),
                    ('chat', {'work_mode':True,'text':'现在几点','mode':'gemma'}),
                    ('archive-session', {'archived':True}),
                    ('rename-session', {'title':'串错的标题'}),
                    ('summarize', {'mode':'gemma'}),
                    ('projects', {'action':'unbind','project':pid}),
                    ('delete-session', {}),
                ]:
                    with self.subTest(action=action, fields=fields), self.assertRaises(urllib.error.HTTPError) as error:
                        post(action, {'session':work,'conversation_mode':'chat',**fields})
                    self.assertEqual(error.exception.code,400)
                self.assertEqual(post('messages', {'session':work,'conversation_mode':'work'})[0],original)
                self.assertEqual(post('projects', {'action':'detail','project':pid})[0]['tasks'],[])
                self.assertEqual(post('projects', {'action':'list','session':work,'conversation_mode':'work'})[0]['current']['id'],pid)
                remaining=post('sessions', {'conversation_mode':'work'})[0]
                self.assertEqual([r['id'] for r in remaining],[work])
                self.assertNotEqual(remaining[0]['title'],'串错的标题')
                task=post('chat', {'session':work,'work_mode':True,'agent':True,'text':'现在几点','mode':'gemma'})[0]
                self.assertTrue(task['answer'])
                with app.database() as db:
                    app.auto_memory.manual(db,'用中文回复')
                post('delete-session', {'session':work,'conversation_mode':'work'})
                self.assertIsNone(post('active-session', {'conversation_mode':'work'})[0]['session'])
                self.assertEqual(post('active-session')[0]['session'],chat)
                with app.database() as db:
                    self.assertIsNone(db.execute('SELECT 1 FROM project_sessions WHERE session_id=?',(work,)).fetchone())
                    self.assertIsNotNone(db.execute("SELECT 1 FROM memories WHERE content='用中文回复'").fetchone())
                previous_task=post('projects', {'action':'detail','project':pid})[0]['tasks'][0]
                self.assertEqual(previous_task['session_id'],work)
                project_chat=post('projects', {'action':'new-chat','project':pid,'conversation_mode':'work'})[0]['id']
                self.assertGreater(project_chat,work)
                self.assertEqual(post('sessions', {'conversation_mode':'work'})[0][0]['id'],project_chat)
                post('delete-session', {'session':project_chat,'conversation_mode':'work'})
                replacement=post('new')[0]['id']
                self.assertGreater(replacement,project_chat)
                self.assertIsNone(post('projects', {'action':'list','session':replacement})[0]['current'])
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
                auth.CURRENT.reset(token)


if __name__ == '__main__':
    unittest.main()
