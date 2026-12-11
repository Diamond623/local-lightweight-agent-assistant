import hashlib
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import download_local_media_fast as download


class Response(io.BytesIO):
    def __init__(self, data, headers=None, status=206):
        super().__init__(data)
        self.headers = headers or {}
        self.status = status


class LocalMediaDownloadTests(unittest.TestCase):
    def test_short_response_resumes_from_written_bytes_on_second_route(self):
        responses = [Response(b'ab', {'Content-Range': 'bytes 0-3/4'}),
                     Response(b'cd', {'Content-Range': 'bytes 2-3/4'})]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'piece'
            with patch.object(download.urllib.request, 'urlopen', side_effect=responses) as open_url:
                with patch.object(threading.Event, 'wait'):
                    download.download_range(['https://mirror', 'https://origin'], path, 0, 3,
                                            4, threading.Event())
            requests = [call.args[0] for call in open_url.call_args_list]
            self.assertEqual([(r.full_url, r.get_header('Range')) for r in requests],
                             [('https://mirror', 'bytes=0-3'), ('https://origin', 'bytes=2-3')])
            self.assertEqual(path.read_bytes(), b'abcd')

    def test_existing_corrupt_component_and_legacy_misaligned_segments(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            data = b'0123456789abcdef'
            manifest = {'repo': 'owner/test', 'revision': 'a' * 40}
            item = {'path': 'model', 'size': 16, 'sha256': hashlib.sha256(data).hexdigest()}
            dest = root / 'model'
            dest.write_bytes(b'x' * 16)
            (root / 'model.partial').write_bytes(data[:5])
            pieces = root / 'model.segments'
            pieces.mkdir()
            (pieces / '3-6').write_bytes(data[3:7])
            (pieces / '7-10').write_bytes(data[7:11])
            (pieces / '11-14.headers').write_text('stale headers')
            def serve(request, **kwargs):
                start, end = map(int, request.get_header('Range')[6:].split('-'))
                return Response(data[start:end+1], {'Content-Range': f'bytes {start}-{end}/16'})
            with patch.object(download, 'CHUNK', 4), patch.object(
                    download.urllib.request, 'urlopen', side_effect=serve) as open_url:
                download.fetch(root, manifest, item, workers=2)
                self.assertEqual(open_url.call_count, 2)
                download.fetch(root, manifest, item, workers=2)
                self.assertEqual(open_url.call_count, 2)
            self.assertEqual(dest.read_bytes(), data)
            self.assertFalse(pieces.exists())
            self.assertEqual(len(list(root.glob('*.corrupt'))), 1)

    def test_complete_but_mismatching_mirror_bytes_retry_from_pinned_origin(self):
        with tempfile.TemporaryDirectory() as folder:
            manifest = {'repo': 'owner/test', 'revision': 'a' * 40}
            item = {'path': 'model', 'size': 4, 'sha256': hashlib.sha256(b'good').hexdigest()}
            replies = [Response(b'nope', {'Content-Range': 'bytes 0-3/4'}),
                       Response(b'good', {'Content-Range': 'bytes 0-3/4'})]
            with patch.object(download, 'HOST','https://modelscope.cn'), patch.object(
                    download.urllib.request, 'urlopen', side_effect=replies) as fetch:
                download.fetch(Path(folder), manifest, item, workers=1)
            urls = [call.args[0].full_url for call in fetch.call_args_list]
            self.assertIn('modelscope.cn', urls[0])
            self.assertIn('huggingface.co/owner/test/resolve/' + 'a' * 40, urls[1])
            self.assertEqual((Path(folder)/'model').read_bytes(), b'good')

    def test_official_digest_anchor_cached_for_offline_rechecks(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'download-manifest.json'
            data = b'{}'
            oid = hashlib.sha1(b'blob 2\0' + data).hexdigest()
            path.write_text(json.dumps({'repo':'owner/example','revision':'a'*40,
                                        'files':[{'path':'config.json','size':2}]}))
            upstream = [{'type':'file','path':'config.json','size':2,'oid':oid}]
            with patch.object(download.urllib.request, 'urlopen',
                              return_value=Response(json.dumps(upstream).encode())) as fetch:
                download.checked_manifest(path)
                manifest = download.checked_manifest(path)
                self.assertEqual(fetch.call_count, 1)
            (Path(folder)/'config.json').write_bytes(data)
            self.assertTrue(download.verified(Path(folder)/'config.json',manifest['files'][0]))


if __name__ == '__main__':
    unittest.main()
