"""Account-scoped local generation jobs. No prompt or asset leaves the computer."""
import fcntl
import sys
import json
import os
import stat
from pathlib import Path
import re
import secrets
import subprocess
import threading
import time

LOCK = threading.RLock()
ACTIVE = {}
ROOT = Path(__file__).resolve().parent
PYTHON = ROOT / '.media-venv/bin/python'
MODELS = ROOT / 'models/local-media'
BUSY = {'queued', 'running', 'stopping'}


FOLDERS = {'image': ('image',), 'video': ('video', 'video-text')}
OUTPUT_NAMES = {'image': 'result.png', 'video': 'result.mp4'}
UNAVAILABLE_MESSAGE = '原位置的作品文件不可用，可将文件放回原处或沿用描述重新生成'
CLOSING = threading.Event()


def _size(path):
    try:
        info = path.stat()
        return info.st_size if stat.S_ISREG(info.st_mode) else -1
    except OSError:
        return -1


def _bytes_on_disk(path, size):
    if _size(path) == size:
        return size, True
    prefix = min(size, max(0, _size(path.with_name(path.name + '.partial'))))
    intervals = []
    for part in path.with_name(path.name + '.segments').glob('*'):
        match = re.fullmatch(r'(\d{1,16})-(\d{1,16})', part.name)
        if match:
            start, end = map(int, match.groups())
            stop = min(size, end + 1, start + max(0, _size(part)))
            if stop > max(prefix, start):
                intervals.append((start, stop))
    # Assembly copies bytes into the prefix before deleting individual segments.
    count = cursor = prefix
    for start, stop in sorted(intervals):
        count += max(0, stop - max(cursor, start))
        cursor = max(cursor, stop)
    return count, False


def model_status(kind):
    total = downloaded = 0
    complete = os.access(PYTHON, os.X_OK) and PYTHON.is_file()
    for folder in FOLDERS[kind]:
        base = MODELS / folder
        try:
            items = json.loads((base / 'download-manifest.json').read_text())['files']
            if not isinstance(items, list) or not items:
                raise ValueError('empty manifest')
            seen = set()
            for item in items:
                name, size = Path(item['path']), item['size']
                if (not name.parts or name.is_absolute() or '..' in name.parts or name in seen
                        or type(size) is not int or size < 0):
                    raise ValueError('invalid manifest')
                seen.add(name)
                count, finalized = _bytes_on_disk(base / name, size)
                total += size
                downloaded += count
                complete = complete and finalized
        except (TypeError, KeyError, OSError, ValueError):
            return False, {'downloaded': 0, 'total': 0}
    return complete, {'downloaded': downloaded, 'total': total}


def ready(kind):
    return model_status(kind)[0]


def shutdown():
    with LOCK:
        CLOSING.set()
        threads = [active['thread'] for active in ACTIVE.values()]
        for active in ACTIVE.values():
            active['cancel'].set()
    deadline = time.monotonic() + 15
    for thread in threads:
        thread.join(max(0, deadline - time.monotonic()))


def is_shutting_down():
    return CLOSING.is_set()


def job_dir(directory, job_id):
    if not isinstance(job_id, str) or not re.fullmatch(r'[0-9a-f]{32}', job_id):
        raise ValueError('生成任务编号无效')
    return Path(directory) / 'media' / job_id


def save(folder, record):
    temporary = folder / 'job.json.tmp'
    temporary.write_text(json.dumps(record, ensure_ascii=False))
    temporary.replace(folder / 'job.json')


def download_state():
    if not all((MODELS / folder / 'download-manifest.json').is_file()
               for folder in ('image', 'video', 'video-text')):
        return 'unavailable'
    try:
        with (MODELS / '.download.lock').open('rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return 'running'
    except FileNotFoundError:
        pass
    return 'idle'


def resume_download():
    state = download_state()
    if state == 'unavailable':
        raise ValueError('模型清单尚未安装')
    if state == 'idle':
        with (MODELS / 'download.log').open('a') as log:
            process = subprocess.Popen(
                [sys.executable, '-u', str(ROOT / 'download_local_media_fast.py')],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
                env=dict(os.environ, AURORA_DOWNLOAD_HOST='https://modelscope.cn'))
        threading.Thread(target=process.wait, daemon=True).start()
    return {'ok': True}


def listing(directory):
    result = []
    with LOCK:
        for path in (Path(directory) / 'media').glob('*/job.json'):
            if not re.fullmatch(r'[0-9a-f]{32}', path.parent.name):
                continue
            try:
                record = json.loads(path.read_text())
                if (not isinstance(record, dict) or record.get('id') != path.parent.name
                        or record.get('kind') not in FOLDERS
                        or not isinstance(record.get('created'), (int, float))):
                    continue
                if record['status'] in BUSY and str(path.parent) not in ACTIVE:
                    record.update(status='interrupted', message='上次生成被应用退出中断，可以重新生成')
                    save(path.parent, record)
                result.append(record)
            except (OSError, ValueError, KeyError, TypeError):
                continue
        result.sort(key=lambda record: record['created'], reverse=True)
        result = result[:30]
        for record in result:
            if record['status'] == 'completed':
                output = job_dir(directory, record['id']) / OUTPUT_NAMES[record['kind']]
                if _size(output) <= 0:
                    # Finder can move a work and put it back. Preserve its completed record.
                    record.update(status='unavailable', message=UNAVAILABLE_MESSAGE)
    states = {kind: model_status(kind) for kind in FOLDERS}
    return {'jobs': result, 'download_status': download_state(), 'ready': {k: v[0] for k, v in states.items()},
            'progress': {k: v[1] for k, v in states.items()}}


def delete_history(directory, job_id):
    folder = job_dir(directory, job_id)
    with LOCK:
        if folder.is_symlink() or folder.parent.is_symlink():
            raise ValueError('记录目录无效')
        if str(folder) in ACTIVE:
            raise ValueError('请先停止生成，等任务结束后再删除记录')
        # Remove task metadata and diagnostics. Rendered files stay at their Finder paths.
        for name in ('worker.log', 'job.json.tmp', 'job.json'):
            (folder / name).unlink(missing_ok=True)
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    return {'ok': True}


def cancel(directory, job_id):
    folder = job_dir(directory, job_id)
    with LOCK:
        active = ACTIVE.get(str(folder))
        if active and active['record']['status'] in BUSY:
            active['cancel'].set()
            active['record'].update(status='stopping', message='正在停止生成')
            save(folder, active['record'])
    return {'ok': True}


def start(directory, obj, prepare, release):
    """Caller holds the application's inference lock until release is called."""
    kind, prompt = obj.get('kind'), obj.get('prompt')
    if kind not in ('image', 'video'):
        raise ValueError('请选择图片或视频')
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 2000:
        raise ValueError('请填写 1—2000 字的画面描述')
    if not ready(kind):
        raise ValueError('本地生成组件尚未下载完整，请等待安装完成')
    folder = job_dir(directory, secrets.token_hex(16))
    record = {'id': folder.name, 'kind': kind, 'prompt': prompt.strip(),
              'seed': secrets.randbelow(2**31), 'created': time.time(),
              'status': 'queued', 'message': '正在准备本地生成'}
    active = {'cancel': threading.Event(), 'record': record}
    thread = threading.Thread(target=run, args=(folder, record, active, prepare, release), daemon=True)
    active['thread'] = thread
    with LOCK:
        if CLOSING.is_set():
            raise ValueError('Aurora 正在退出')
        folder.mkdir(parents=True, mode=0o700)
        save(folder, record)
        ACTIVE[str(folder)] = active
        try:
            thread.start()
        except BaseException:
            ACTIVE.pop(str(folder), None)
            record.update(status='failed', message='生成线程未能启动')
            save(folder, record)
            raise
        return dict(record)


def run(folder, record, active, prepare, release):
    process = None
    output = folder / OUTPUT_NAMES[record['kind']]
    try:
        if active['cancel'].is_set():
            raise InterruptedError('已停止')
        prepare()
        if active['cancel'].is_set():
            raise InterruptedError('已停止')
        with LOCK:
            if active['cancel'].is_set():
                raise InterruptedError('已停止')
            record.update(status='running', message='正在加载模型')
            save(folder, record)
        environment = dict(os.environ, HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
                           HF_HUB_DISABLE_TELEMETRY='1', PYTORCH_ENABLE_MPS_FALLBACK='1')
        with (folder / 'worker.log').open('w') as log:
            process = subprocess.Popen(
                [str(PYTHON), '-u', str(ROOT / 'media_worker.py')],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                text=True, env=environment, cwd=ROOT)
            payload = dict(record, models=str(MODELS), output=str(output), parent_pid=os.getpid())
            process.stdin.write(json.dumps(payload))
            process.stdin.close()
            def read_progress():
                for line in process.stdout:
                    try:
                        message = json.loads(line).get('message')
                        if message:
                            with LOCK:
                                if record['status'] != 'running':
                                    continue
                                record['message'] = str(message)[:180]
                                save(folder, record)
                    except (ValueError, OSError):
                        pass
            reader = threading.Thread(target=read_progress, daemon=True)
            reader.start()
            began = time.monotonic()
            critical = 0
            while process.poll() is None:
                if active['cancel'].wait(2):
                    raise InterruptedError('已停止生成')
                pressure = subprocess.run(
                    ['/usr/sbin/sysctl', '-n', 'kern.memorystatus_vm_pressure_level'],
                    capture_output=True, text=True, timeout=3).stdout.strip()
                critical = critical + 1 if pressure == '4' else 0
                if critical >= 3:
                    raise RuntimeError('系统持续严重内存压力，已停止本次生成')
                if time.monotonic() - began > 1800:
                    raise RuntimeError('本次生成超过 30 分钟，已停止，可重试较简单的画面')
            reader.join(timeout=5)
            if active['cancel'].is_set():
                raise InterruptedError('已停止生成')
            if process.returncode or not output.is_file() or not output.stat().st_size:
                raise RuntimeError('本地模型生成失败，诊断日志保存在本次作品目录')
        with LOCK:
            if active['cancel'].is_set():
                raise InterruptedError('已停止生成')
            record.update(status='completed', message='已完成', elapsed=round(time.monotonic()-began, 1))
            save(folder, record)
    except Exception as exc:
        with LOCK:
            record.update(status='cancelled' if isinstance(exc, InterruptedError) else 'failed',
                          message=str(exc)[:300])
            save(folder, record)
    finally:
        try:
            if process and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            if process is not None:
                process.stdin.close()
                process.stdout.close()
            if record['status'] != 'completed':
                output.unlink(missing_ok=True)
        finally:
            try:
                release()
            finally:
                with LOCK:
                    ACTIVE.pop(str(folder), None)


def result_file(directory, job_id):
    folder = job_dir(directory, job_id)
    record = json.loads((folder / 'job.json').read_text())
    if record.get('status') != 'completed':
        raise ValueError('作品尚未生成完成')
    output = folder / OUTPUT_NAMES[record['kind']]
    if _size(output) <= 0:
        raise ValueError(UNAVAILABLE_MESSAGE)
    return output
