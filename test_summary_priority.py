"""Foreground requests must preempt background summary inference."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import app
import generation


class SummaryPriorityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.data = patch.object(app, 'DATA', Path(self.temp.name))
        self.data.start()
        self.account = app.auth.CURRENT.set(None)
        self.started = threading.Event()
        self.done = threading.Event()
        with app.database() as db:
            self.sid = db.execute("INSERT INTO sessions(title,created) VALUES('test','now')").lastrowid
            for i in range(16):
                db.execute('INSERT INTO messages(session_id,role,content,created) VALUES(?,?,?,?)',
                           (self.sid, 'user' if i % 2 == 0 else 'assistant', 'history ' + str(i), 'now'))

    def tearDown(self):
        app.preempt_summary()
        if app.SUMMARY_LOCK.acquire(timeout=3):
            app.SUMMARY_LOCK.release()
        app.auth.CURRENT.reset(self.account)
        self.data.stop()
        self.temp.cleanup()

    def slow_summary(self, url, payload, cancelled, timeout=120):
        self.started.set()
        try:
            # The test signals stop via the normal foreground request path.
            for _ in range(1000):
                if cancelled():
                    raise generation.Cancelled('preempted')
                self.done.wait(.005)
            raise RuntimeError('summary was not cancelled')
        finally:
            self.done.set()

    def test_new_message_interrupts_summary_and_preserves_history(self):
        handler = Mock()
        result = {'route': 'system', 'answer': 'new answer', 'user_message_id': 1}
        with patch.object(app, 'model_info', return_value='test'), \
             patch.object(generation, 'request_json', side_effect=self.slow_summary), \
             patch.object(app, 'chat', return_value=result) as chat:
            self.assertTrue(app.schedule_summary(self.sid, 'text', force=True))
            self.assertTrue(self.started.wait(2))
            app.Handler.chat_request(handler, {'session': self.sid, 'text': 'new question', 'mode': 'text'})
            chat.assert_called_once()
            handler.reply.assert_called_once_with(result)
            self.assertTrue(self.done.wait(1))
        with app.database() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM messages').fetchone()[0], 16)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM summaries').fetchone()[0], 0)
        self.assertFalse(app.CHAT_LOCK.locked())

    def test_cancel_during_idle_wait_releases_summary_slot(self):
        with patch.object(app, 'SUMMARY_IDLE_SECONDS', 9999):
            app.LAST_INTERACTION = app.time.monotonic()
            self.assertTrue(app.schedule_summary(self.sid, 'text'))
            self.assertTrue(app.preempt_summary())
            self.assertTrue(app.SUMMARY_LOCK.acquire(timeout=1))
            app.SUMMARY_LOCK.release()
            self.assertFalse(app.SUMMARY_STATE['running'])

    def test_late_response_cannot_save_after_cancellation(self):
        stop = threading.Event()
        def late_result(*args, **kwargs):
            stop.set()
            return {'choices': [{'message': {'content': 'late summary'}}]}
        with patch.object(app, 'model_info', return_value='test'), patch.object(generation, 'request_json', side_effect=late_result):
            with self.assertRaises(generation.Cancelled):
                app.summarize_session(self.sid, 'text', force=True, cancelled=stop.is_set)
        with app.database() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM summaries').fetchone()[0], 0)
