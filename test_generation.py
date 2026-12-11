import io
import json
from contextlib import ExitStack
from pathlib import Path
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
import app
import generation


def sse(*events,done=True):
    payload=b''.join(b'data: '+json.dumps(e).encode()+b'\n\n' for e in events)
    return io.BytesIO(payload+(b'data: [DONE]\n\n' if done else b''))

class StreamTests(unittest.TestCase):
    def test_cancel_while_model_is_silent_or_has_not_sent_headers(self):
        for headers in (False, True):
            with self.subTest(headers=headers):
                entered, release, stop = threading.Event(), threading.Event(), threading.Event()
                class SilentModel(BaseHTTPRequestHandler):
                    def log_message(self, *args): pass
                    def do_POST(self):
                        self.rfile.read(int(self.headers['Content-Length']))
                        if headers:
                            self.send_response(200); self.end_headers(); self.wfile.flush()
                        entered.set()
                        release.wait(3)
                server = ThreadingHTTPServer(('127.0.0.1', 0), SilentModel)
                threading.Thread(target=server.serve_forever, daemon=True).start()
                errors, finished = [], threading.Event()
                def run():
                    try:
                        generation.completion(f'http://127.0.0.1:{server.server_port}/', {}, lambda _: None, stop.is_set)
                    except Exception as error:
                        errors.append(error)
                    finally:
                        finished.set()
                worker = threading.Thread(target=run, daemon=True); worker.start()
                try:
                    self.assertTrue(entered.wait(1))
                    stop.set()
                    self.assertTrue(finished.wait(.8), 'Stop must not wait for the model socket timeout')
                    self.assertIsInstance(errors[0], generation.Cancelled)
                finally:
                    release.set(); worker.join(1); server.shutdown(); server.server_close()

    def test_search_planner_can_be_cancelled_before_headers(self):
        entered, release, stop = threading.Event(), threading.Event(), threading.Event()
        def open_later(*args, **kwargs):
            entered.set(); release.wait(2)
            return io.BytesIO(b'{}')
        errors, finished = [], threading.Event()
        def run():
            try: generation.request_json('http://127.0.0.1/test', {}, stop.is_set)
            except Exception as error: errors.append(error)
            finally: finished.set()
        with patch.object(generation.urllib.request, 'urlopen', side_effect=open_later):
            worker=threading.Thread(target=run);worker.start()
            try:
                self.assertTrue(entered.wait(1));stop.set()
                self.assertTrue(finished.wait(.8));self.assertIsInstance(errors[0],generation.Cancelled)
            finally: release.set();worker.join(1)

    def test_deltas_are_joined_without_reasoning(self):
        events=[]
        source=sse({'choices':[{'delta':{'reasoning_content':'private reasoning'}}]}, {'choices':[{'delta':{'content':'你好'}}]}, {'choices':[{'delta':{'content':'世界'},'finish_reason':'stop'}]})
        with patch.object(generation.urllib.request,'urlopen',return_value=source):
            result=generation.completion('http://127.0.0.1:8082/v1/chat/completions',{},events.append,lambda:False)
        self.assertEqual(result['choices'][0]['message']['content'],'你好世界')
        self.assertNotIn('private',str(events))
    def test_premature_eof_is_not_success(self):
        with patch.object(generation.urllib.request,'urlopen',return_value=sse({'choices':[{'delta':{'content':'半句'}}]},done=False)):
            with self.assertRaisesRegex(RuntimeError,'中断'):
                generation.completion('http://127.0.0.1/test',{},lambda _:None,lambda:False)
    def test_done_without_finish_reason_does_not_save_a_partial_answer(self):
        with patch.object(generation.urllib.request,'urlopen',return_value=sse({'choices':[{'delta':{'content':'半句'}}]})):
            with self.assertRaisesRegex(RuntimeError,'中断'):
                generation.completion('http://127.0.0.1/test',{},lambda _:None,lambda:False)
    def test_cancel_closes_upstream(self):
        stop=threading.Event();source=sse({'choices':[{'delta':{'content':'半句'}}]})
        with patch.object(generation.urllib.request,'urlopen',return_value=source):
            with self.assertRaises(generation.Cancelled):
                generation.completion('http://127.0.0.1/test',{},lambda _:stop.set(),stop.is_set)
        self.assertTrue(source.closed)

class StreamApiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.patch=patch.object(app,'DATA',Path(self.temp.name));self.patch.start()
        self.server=app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.base=f'http://127.0.0.1:{self.server.server_port}'
        _,self.cookie=app.auth.api(app.DATA,'register',{'username':'tester','display_name':'测试','password':'test-password-123'},None,'')
        self.sid=self.post('new',{})['id']
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.patch.stop();self.temp.cleanup()
    def request(self,path,data):
        return urllib.request.Request(self.base+'/api/'+path,data=json.dumps(data).encode(),headers={'Content-Type':'application/json','X-Local-Token':app.TOKEN,'Cookie':self.cookie})
    def post(self,path,data):
        with urllib.request.urlopen(self.request(path,data),timeout=5) as response:return json.load(response)
    def test_preferences_persist_and_reject_invalid_values(self):
        self.post('preferences',{'mode':'text','online':True,'auto_start':False})
        self.assertEqual(self.post('preferences',{}),{'mode':'text','online':True,'auto_start':False})
        with self.assertRaises(urllib.error.HTTPError) as error:self.post('preferences',{'online':'yes'})
        error.exception.close()
        self.assertTrue(self.post('preferences',{})['online'])
    def test_ndjson_works_and_cancellation_does_not_save_partial(self):
        def fake(url,payload,emit,cancelled,timeout=240):
            emit({'type':'delta','text':'半句'})
            deadline=time.monotonic()+3
            while not cancelled() and time.monotonic()<deadline:time.sleep(.005)
            if cancelled():raise generation.Cancelled('已停止生成')
            raise RuntimeError('test cancellation was not received')
        with patch.object(app,'model_info',return_value='test'),patch.object(app,'check_external_models'),patch.object(app.generation,'completion',side_effect=fake):
            with urllib.request.urlopen(self.request('chat',{'session':self.sid,'text':'解释归结法','mode':'gemma','online':True,'stream':True,'request':'this-job'}),timeout=5) as response:
                events=[]
                for line in response:
                    event=json.loads(line);events.append(event)
                    if event['type']=='delta':
                        self.assertFalse(self.post('cancel',{'session':self.sid,'request':'wrong-job'})['cancelled'])
                        self.assertTrue(self.post('cancel',{'session':self.sid,'request':'this-job'})['cancelled'])
                self.assertTrue(events[-1]['cancelled'])
        self.assertFalse(app.CHAT_LOCK.locked())
        self.assertEqual(self.post('messages',{'session':self.sid}),[])
    def test_direct_remember_stream_saves_complete_result(self):
        with patch.object(app,'model_info',return_value=None):
            with urllib.request.urlopen(self.request('chat',{'session':self.sid,'text':'记住：用中文简短回答','mode':'gemma','online':True,'stream':True}),timeout=5) as response:
                events=[json.loads(line) for line in response]
        self.assertEqual(events[-1]['type'],'result')
        self.assertIn('已记住',events[-1]['answer'])
        self.assertEqual(len(self.post('messages',{'session':self.sid})),2)
        self.assertEqual(len(self.post('memories',{})),1)

    def test_parallel_streams_and_queue_cancel_are_isolated(self):
        other = self.post('new', {'conversation_mode': 'work'})['id']
        queued = self.post('new', {})['id']
        waiting = self.post('new', {})['id']
        finish_first = threading.Event()

        def fake(url, payload, emit, cancelled, timeout=240):
            prompt = payload['messages'][-1]['content']
            emit({'type': 'delta', 'text': prompt})
            if prompt == '问题一':
                self.assertTrue(finish_first.wait(5))
            elif prompt == '问题二':
                deadline = time.monotonic() + 5
                while not cancelled() and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertTrue(cancelled())
                raise generation.Cancelled('已停止生成')
            return {'choices': [{'message': {'content': prompt+'的答案'}, 'finish_reason': 'stop'}]}

        def open_stream(sid, prompt, model='gemma', mode='chat'):
            return urllib.request.urlopen(self.request('chat', {'session': sid, 'text': prompt,
                'mode': model, 'conversation_mode': mode, 'request': prompt, 'stream': True}), timeout=6)

        def until(stream, predicate):
            for line in stream:
                event = json.loads(line)
                if predicate(event):
                    return event
            self.fail('Stream ended before the expected event')

        with patch.object(app,'model_info',return_value='fixture'), patch.object(app,'start_model'), \
                patch.object(app,'port_in_use',return_value=False), \
                patch.object(app.generation,'completion',side_effect=fake), ExitStack() as streams:
            first = streams.enter_context(open_stream(self.sid, '问题一'))
            self.assertEqual(until(first, lambda e:e['type']=='delta')['text'], '问题一')
            try:
                second = streams.enter_context(open_stream(other, '问题二', mode='work'))
                self.assertEqual(until(second, lambda e:e['type']=='delta')['text'], '问题二')
                with self.assertRaises(urllib.error.HTTPError) as rejected:
                    open_stream(other, '同一对话重复发送', mode='work')
                rejected.exception.close()
                third = streams.enter_context(open_stream(queued, '换模型查询', 'qwen35'))
                self.assertTrue(until(third, lambda e:e.get('queued'))['queued'])
                fourth = streams.enter_context(open_stream(waiting, '等待中的问题', 'qwen35'))
                self.assertTrue(until(fourth, lambda e:e.get('queued'))['queued'])
                self.assertFalse(self.post('cancel', {'session': waiting, 'request': '问题一'})['cancelled'])
                self.assertTrue(self.post('cancel', {'session': waiting, 'request': '等待中的问题'})['cancelled'])
                self.assertTrue(until(fourth, lambda e:e['type']=='error')['cancelled'])
                self.assertTrue(self.post('cancel', {'session': other, 'request': '问题二'})['cancelled'])
                self.assertTrue(until(second, lambda e:e['type']=='error')['cancelled'])
                self.assertTrue(app.CHAT_LOCK.locked())
            finally:
                finish_first.set()
            self.assertEqual(until(first, lambda e:e['type']=='result')['answer'], '问题一的答案')
            self.assertEqual(until(third, lambda e:e['type']=='result')['answer'], '换模型查询的答案')
        self.assertEqual([row['content'] for row in self.post('messages', {'session': self.sid})], ['问题一', '问题一的答案'])
        self.assertEqual(self.post('messages', {'session': other}), [])
        self.assertEqual(self.post('messages', {'session': waiting}), [])

if __name__=='__main__':unittest.main()
