"""Resume and verify Aurora's pinned local sparse model download."""
import fcntl
import hashlib
from pathlib import Path
import subprocess
import time


ROOT = Path(__file__).resolve().parent
DEST = ROOT / 'models/qwen3.5-35b-a3b/Qwen3.5-35B-A3B-Q3_K_M.gguf'
PART = DEST.with_suffix('.gguf.modelscope.partial')
SIZE = 16356375168
SHA256 = '5607c8fcc8b04ada7d1a1152b9a5b6c1e67e6768232c16f6b03d9719d5ab1b2d'
URL = ('https://modelscope.cn/models/unsloth/Qwen3.5-35B-A3B-GGUF/resolve/'
       '645c01cc0329777db4171bef0ab864b55aa7b04b/'
       'Qwen3.5-35B-A3B-Q3_K_M.gguf?download=true')


def verified(path):
    if not path.is_file() or path.stat().st_size != SIZE:
        return False
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(8 * 1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest() == SHA256


def main():
    DEST.parent.mkdir(parents=True, exist_ok=True)
    print('从魔搭下载约 16.36GB；中断后可再次运行此脚本续传。', flush=True)
    lock_path = DEST.parent / '.download.lock'
    with lock_path.open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('下载已在另一个窗口运行，请查看原窗口。')
        if verified(DEST):
            print('稀疏模型已安装并通过校验。')
            return
        for attempt in range(10):
            if PART.exists() and PART.stat().st_size == SIZE:
                break
            done = PART.stat().st_size if PART.exists() else 0
            print(f'已下载 {done / 1e9:.2f} / {SIZE / 1e9:.2f} GB，正在续传…', flush=True)
            result = subprocess.run([
                'curl', '-fL', '-C', '-', '--connect-timeout', '20',
                '--speed-time', '60', '--speed-limit', '32768',
                URL, '-o', str(PART)])
            if result.returncode == 0:
                break
            if result.returncode in (23, 33):
                raise RuntimeError('磁盘写入或续传失败，请检查上面的下载提示。已下载部分保留。')
            if attempt == 9:
                raise RuntimeError('连续重连失败，已保留进度，请稍后再试。')
            print('连接中断或持续低速，稍后从已下载位置重连。', flush=True)
            time.sleep(min(3 * (attempt + 1), 15))
        print('下载结束，正在核对 SHA-256，请稍候…', flush=True)
        if not verified(PART):
            raise RuntimeError('模型文件大小或 SHA-256 校验失败；未启用此文件。')
        PART.replace(DEST)
    print('下载完成并通过校验。重启 Aurora 后选择“稀疏模式”。')


if __name__ == '__main__':
    main()
