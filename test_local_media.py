"""Behavior at the boundary between the local generation server and its worker."""
from pathlib import Path
import json
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import local_media as media


WORKER = """
import json, os, pathlib, sys, time
job = json.load(sys.stdin)
assert not sys.argv[1:] and os.environ['HF_HUB_OFFLINE'] == '1'
print(json.dumps({'message':'worker started'}), flush=True)
if job['prompt'] == 'wait':
    pathlib.Path(job['output']).write_bytes(b'incomplete')
    time.sleep(60)
else:
    pathlib.Path(job['output']).write_bytes(b'fixture')
"""


class LocalMediaTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.account = self.root / 'account'
        self.other_account = self.root / 'other'
        self.models = self.root / 'models'
        (self.root / 'media_worker.py').write_text(WORKER)
        patches = patch.multiple(media, MODELS=self.models, PYTHON=Path(sys.executable),
                                 ROOT=self.root, ACTIVE={}, CLOSING=threading.Event())
        patches.start()
        self.addCleanup(patches.stop)
        self.addCleanup(media.shutdown)
        self.finished = threading.Event()
        self.model = self.models / 'image' / 'weights'
        self.model.parent.mkdir(parents=True)
        (self.model.parent / 'download-manifest.json').write_text(
            json.dumps({'files': [{'path': 'weights', 'size': 100}]}))

    def test_partial_coverage_handles_overlap_and_requires_finalized_model(self):
        self.model.with_suffix('.partial').write_bytes(bytes(40))
        parts = self.model.with_suffix('.segments')
        parts.mkdir()
        for name, length in [('20-50', 31), ('45-70', 26), ('80-99', 10), ('10-19.headers', 100)]:
            (parts / name).write_bytes(bytes(length))
        info = media.listing(self.account)
        self.assertEqual(info['progress']['image'], {'downloaded': 81, 'total': 100})
        self.assertFalse(info['ready']['image'])
        self.model.write_bytes(bytes(100))
        self.assertTrue(media.ready('image'))

    def start(self, prompt):
        self.model.write_bytes(bytes(100))
        return media.start(self.account, {'kind': 'image', 'prompt': prompt},
                           lambda: None, self.finished.set)['id']

    def wait_running(self):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            job = media.listing(self.account)['jobs'][0]
            if job['message'] == 'worker started':
                return
            time.sleep(.01)
        self.fail('worker did not start')

    def test_completed_result_is_private_to_account(self):
        job_id = self.start('draw')
        self.assertTrue(self.finished.wait(5))
        self.assertEqual(media.result_file(self.account, job_id).read_bytes(), b'fixture')
        self.assertFalse(media.listing(self.other_account)['jobs'])
        with self.assertRaises(FileNotFoundError):
            media.result_file(self.other_account, job_id)
        with self.assertRaises(ValueError):
            media.result_file(self.account, '../other')

    def test_delete_history_preserves_file_and_other_accounts(self):
        job_id = self.start('draw')
        self.assertTrue(self.finished.wait(5))
        media.shutdown()
        output = media.result_file(self.account, job_id)
        media.delete_history(self.other_account, job_id)
        self.assertEqual(len(media.listing(self.account)['jobs']), 1)
        media.delete_history(self.account, job_id)
        media.delete_history(self.account, job_id)
        self.assertEqual(media.listing(self.account)['jobs'], [])
        self.assertEqual(output.read_bytes(), b'fixture')
        self.assertFalse((output.parent / 'worker.log').exists())

    def test_moved_or_empty_work_becomes_available_again_when_restored(self):
        for kind, filename in [('image', 'result.png'), ('video', 'result.mp4')]:
            with self.subTest(kind=kind):
                account = self.root / kind
                folder = media.job_dir(account, 'a' * 32)
                folder.mkdir(parents=True)
                media.save(folder, {'id': folder.name, 'kind': kind, 'created': 1,
                                    'status': 'completed', 'message': '已完成', 'prompt': '海边'})
                output = folder / filename
                output.write_bytes(b'fixture')
                moved = output.rename(folder / 'moved')
                for empty in (False, True):
                    if empty:
                        output.touch()
                    view, = media.listing(account)['jobs']
                    self.assertEqual(view['status'], 'unavailable')
                    self.assertEqual(view['prompt'], '海边')
                    with self.assertRaisesRegex(ValueError, '作品文件不可用'):
                        media.result_file(account, folder.name)
                moved.replace(output)
                restored, = media.listing(account)['jobs']
                self.assertEqual(restored['status'], 'completed')
                self.assertEqual(restored['message'], '已完成')
                self.assertEqual(media.result_file(account, folder.name).read_bytes(), b'fixture')

    def test_cancellation_releases_model_and_discards_partial_output(self):
        job_id = self.start('wait')
        self.wait_running()
        with self.assertRaisesRegex(ValueError, '停止生成'):
            media.delete_history(self.account, job_id)
        media.cancel(self.other_account, job_id)
        self.assertFalse(self.finished.is_set())
        media.cancel(self.account, job_id)
        self.assertTrue(self.finished.wait(4))
        self.assertEqual(media.listing(self.account)['jobs'][0]['status'], 'cancelled')
        self.assertFalse((media.job_dir(self.account, job_id) / 'result.png').exists())

    def test_shutdown_stops_worker_and_rejects_late_job(self):
        self.start('wait')
        self.wait_running()
        media.shutdown()
        self.assertTrue(self.finished.is_set())
        self.assertFalse(media.ACTIVE)
        with self.assertRaisesRegex(ValueError, '退出'):
            self.start('late')

    def test_interrupted_server_job_reconciles(self):
        folder = media.job_dir(self.account, 'a' * 32)
        folder.mkdir(parents=True)
        media.save(folder, {'id': folder.name, 'status': 'running', 'kind': 'image', 'created': 1})
        self.assertEqual(media.listing(self.account)['jobs'][0]['status'], 'interrupted')
        self.assertEqual(json.loads((folder / 'job.json').read_text())['status'], 'interrupted')


if __name__ == '__main__':
    unittest.main()
