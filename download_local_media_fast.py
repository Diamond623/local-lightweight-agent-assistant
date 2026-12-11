"""Download pinned media weights, resuming partial HTTP ranges and verifying Git/LFS digests."""
import concurrent.futures
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import threading
import time
import urllib.request

ROOT = Path(__file__).resolve().parent / 'models/local-media'
HOST = os.environ.get('AURORA_DOWNLOAD_HOST', 'https://huggingface.co').rstrip('/')
CHUNK = 16 * 1024 * 1024
RANGE_NAME = re.compile(r'(\d+)-(\d+)')
NETWORK_ERRORS = (OSError, http.client.HTTPException)


def verified(path, item):
    if not path.is_file() or path.stat().st_size != item['size']:
        return False
    with path.open('rb') as stream:
        if 'sha256' in item:
            return hashlib.file_digest(stream, 'sha256').hexdigest() == item['sha256']
        digest = hashlib.sha1(f'blob {item["size"]}\0'.encode())
        while block := stream.read(1024 * 1024):
            digest.update(block)
        return digest.hexdigest() == item['git_blob']


def checked_manifest(path):
    manifest = json.loads(path.read_text())
    if all(re.fullmatch('[a-f0-9]{64}', item.get('sha256', ''))
           or re.fullmatch('[a-f0-9]{40}', item.get('git_blob', '')) for item in manifest['files']):
        return manifest
    revision = manifest['revision']
    if not re.fullmatch('[a-f0-9]{40}', revision):
        raise ValueError('缺少有效的固定模型版本')
    url = f'https://huggingface.co/api/models/{manifest["repo"]}/tree/{revision}?recursive=true'
    entries = {}
    while url:
        # Digests always come from the upstream repository, even when weights use a mirror.
        for attempt in range(4):
            try:
                with urllib.request.urlopen(url, timeout=45) as response:
                    page = json.load(response)
                    links = response.headers.get('Link', '')
                break
            except NETWORK_ERRORS:
                if attempt == 3:
                    raise
                time.sleep(2 ** attempt)
        entries.update((entry['path'], entry) for entry in page if entry['type'] == 'file')
        next_link = re.search(r'<(https://huggingface\.co/[^>]+)>;\s*rel="next"', links)
        url = next_link.group(1) if next_link else ''
    for item in manifest['files']:
        entry = entries[item['path']]
        if entry['size'] != item['size']:
            raise ValueError('模型清单大小不一致：' + item['path'])
        if 'lfs' in entry:
            digest = entry['lfs']['oid']
            if not re.fullmatch('[a-f0-9]{64}', digest):
                raise ValueError('缺少文件 SHA-256：' + item['path'])
            item['sha256'] = digest
        else:
            digest = entry['oid']
            if not re.fullmatch('[a-f0-9]{40}', digest):
                raise ValueError('缺少文件 Git 校验值：' + item['path'])
            item['git_blob'] = digest
    temporary = path.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(manifest, ensure_ascii=False))
    temporary.replace(path)
    return manifest


def download_range(urls, path, start, end, total, stop):
    length = end - start + 1
    for attempt in range(5):
        if stop.is_set():
            raise InterruptedError('下载已暂停')
        have = path.stat().st_size if path.exists() else 0
        if have == length:
            return path
        if have > length:
            raise ValueError('分段大小异常：' + path.name)
        offset = start + have
        url = urls[attempt % len(urls)]
        request = urllib.request.Request(url, headers={
            'Range': f'bytes={offset}-{end}', 'Accept-Encoding': 'identity',
        })
        try:
            with urllib.request.urlopen(request, timeout=45) as response:
                expected = f'bytes {offset}-{end}/{total}'
                valid = (response.status == 206 and response.headers.get('Content-Range') == expected
                         or response.status == 200 and offset == 0 and end == total - 1)
                if not valid or response.headers.get('Content-Encoding', 'identity') != 'identity':
                    raise OSError('服务器返回的分段范围不符')
                with path.open('ab') as output:
                    remaining = length - have
                    while remaining:
                        if stop.is_set():
                            raise InterruptedError('下载已暂停')
                        block = response.read(min(256 * 1024, remaining))
                        if not block:
                            raise OSError('连接提前结束')
                        output.write(block)
                        remaining -= len(block)
            return path
        except NETWORK_ERRORS as exc:
            if stop.is_set() or attempt == 4:
                raise
            print(f'{path.name} 连接中断，保留已传数据，正在重试 ({attempt + 1}/4)：{exc}', flush=True)
            stop.wait(2 ** attempt)


def ranges_for(pieces, offset, size):
    # A crash during merge may leave the prefix partway through a valid segment.
    first = offset
    for path in pieces.iterdir():
        match = RANGE_NAME.fullmatch(path.name)
        if match:
            start, end = map(int, match.groups())
            if start <= offset <= end and end == min(size - 1, start + CHUNK - 1):
                first = start
                break
    return [(start, min(size - 1, start + CHUNK - 1)) for start in range(first, size, CHUNK)]


def merge_ranges(urls, destination, size, workers):
    partial = destination.with_name(destination.name + '.partial')
    offset = partial.stat().st_size if partial.exists() else 0
    if offset > size:
        raise ValueError('临时文件大小异常：' + str(partial))
    pieces = destination.with_name(destination.name + '.segments')
    pieces.mkdir(exist_ok=True)
    stop = threading.Event()
    began = time.monotonic()
    ranges = ranges_for(pieces, offset, size)
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
    try:
        futures = {bounds: pool.submit(download_range, urls, pieces / f'{bounds[0]}-{bounds[1]}',
                                       *bounds, size, stop) for bounds in ranges}
        with partial.open('ab') as output:
            for start, end in ranges:
                piece = futures[start, end].result()
                with piece.open('rb') as source:
                    source.seek(max(0, output.tell() - start))
                    shutil.copyfileobj(source, output, length=1024 * 1024)
                output.flush()
                os.fsync(output.fileno())
                piece.unlink()
                done = end + 1
                rate = (done - offset) / max(.01, time.monotonic() - began)
                print(f'{destination.name}  {done/size:.1%}  {rate/1e6:.2f} MB/s', flush=True)
    finally:
        stop.set()
        pool.shutdown(wait=True, cancel_futures=True)
    return partial


def quarantine(path):
    saved = path.with_name(f'{path.name}.{time.time_ns()}.corrupt')
    path.replace(saved)
    print('校验不通过，旧文件已保留为 ' + str(saved), flush=True)


def fetch(root, manifest, item, workers):
    destination = root / item['path']
    if verified(destination, item):
        return
    if destination.exists():
        quarantine(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    repo, revision = manifest['repo'], manifest['revision']
    origin_url = f'https://huggingface.co/{repo}/resolve/{revision}/{item["path"]}'
    primary_url = (f'https://modelscope.cn/models/{repo}/resolve/master/{item["path"]}'
                   if HOST == 'https://modelscope.cn' else
                   f'{HOST}/{repo}/resolve/{revision}/{item["path"]}')
    urls = list(dict.fromkeys([primary_url, origin_url]))
    pieces = destination.with_name(destination.name + '.segments')
    for attempt in range(2):
        partial = merge_ranges(urls if attempt == 0 else [origin_url], destination, item['size'], workers)
        passed = verified(partial, item)
        if passed:
            partial.replace(destination)
        else:
            quarantine(partial)
        # Old versions leave curl headers and stale fragments after interrupted merges.
        for path in pieces.iterdir():
            if re.fullmatch(r'\d+-\d+(?:\.headers)?', path.name):
                path.unlink()
        if not any(pieces.iterdir()):
            pieces.rmdir()
        if passed:
            print('已校验：' + item['path'], flush=True)
            return
        if attempt:
            raise RuntimeError('重新下载后校验仍不符，请检查下载源：' + item['path'])


def main():
    workers = int(os.environ.get('AURORA_DOWNLOAD_WORKERS', '24'))
    if not 1 <= workers <= 32:
        raise SystemExit('并发数应在 1 到 32 之间')
    with (ROOT / '.download.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit('已有加速下载正在运行')
        for name in ('image', 'video', 'video-text'):
            folder = ROOT / name
            manifest = checked_manifest(folder / 'download-manifest.json')
            for item in manifest['files']:
                fetch(folder, manifest, item, workers)
    print('全部模型已下载并通过完整性校验', flush=True)


if __name__ == '__main__':
    main()
