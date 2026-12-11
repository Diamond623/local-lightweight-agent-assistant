"""Extract document text locally; bounded excerpts for small model contexts."""
import base64
import codecs
import io
import hashlib
import json
import re
from pathlib import Path
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import memory_engine

ROOT = Path(__file__).resolve().parent
PAGE_SELECTOR = re.compile(r'第\s*(\d{1,9})\s*(?:页?\s*[-–—~～至到]\s*第?\s*(\d{1,9})\s*)?页')
CHARACTER_SELECTOR = re.compile(
    r'第\s*(\d{1,9})\s*(?:[-–—至到]\s*第?\s*(\d{1,9})\s*(?:个)?字符|(?:个)?字符\s*(?:继续|开始|起))')


def extract(name, encoded):
    if len(encoded) > 28_000_000:
        raise ValueError('文件超过 20MB，请拆分后上传')
    data = base64.b64decode(encoded, validate=True)
    if len(data) > 20_000_000:
        raise ValueError('文件超过 20MB')
    suffix = Path(name).suffix.lower()
    warnings, images, pages = [], [], None
    if suffix == '.docx':
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = z.getinfo('word/document.xml')
            if info.file_size > 8_000_000:
                raise ValueError('Word 解压后内容过大，请拆分')
            root = ET.fromstring(z.read(info))
            ns = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
            inline_spacing = {ns + 'tab': '\t', ns + 'br': '\n', ns + 'cr': '\n'}
            paragraphs = []
            for paragraph in root.iter(ns + 'p'):
                paragraphs.append(''.join(
                    (node.text or '') if node.tag == ns + 't' else inline_spacing.get(node.tag, '')
                    for node in paragraph.iter()))
            text = '\n'.join(paragraphs)
        warnings.append('Word 仅提取正文和表格文字；页眉页脚、内嵌图片、批注和公式对象未解析。')
    elif suffix == '.pdf':
        reader = ROOT / 'PDFRead'
        if not reader.is_file():
            raise ValueError('PDF 读取工具尚未编译，请运行“准备文档工具.command”')
        with tempfile.TemporaryDirectory(prefix='aurora-pdf-') as tmp:
            source = Path(tmp) / 'input.pdf'
            source.write_bytes(data)
            p = subprocess.run([str(reader),str(source)],capture_output=True,timeout=90)
            if p.returncode:
                raise ValueError('PDF 读取失败：' + p.stderr.decode(errors='replace')[:500])
            result = json.loads(p.stdout)
        text, images, pages = result['text'],result['images'],result['pages']
        if result['scanned']:
            warnings.append(f'发现 {result["scanned"]} 页文字较少的页面，仅最多前 2 页转成图片供模型查看；其余扫描页请拆分上传。')
        if result['limited']:
            warnings.append('文件超过本次完整处理范围：最多读取前 200 页文字、2 页扫描图。')
    elif suffix in {'.txt','.md','.csv','.json','.py','.c','.cpp','.h'}:
        # UTF-32LE starts with the same two bytes as UTF-16LE.
        if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
            encodings = ('utf-32',)
        elif data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            encodings = ('utf-16',)
        else:
            encodings = ('utf-8-sig', 'gb18030')
        for encoding in encodings:
            try:
                text = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ValueError('无法识别文本编码，请将文件另存为 UTF-8 后再上传。')
        if '\x00' in text:
            raise ValueError('文本包含无法读取的内容，请确认文件格式并另存为 UTF-8。')
    else:
        raise ValueError('支持 PDF、DOCX、TXT、Markdown、CSV 和常见代码文本；旧版 DOC 请先另存为 DOCX。')
    if len(text) > 200000:
        warnings.append('正文超过 20 万字符，当前只保留前 20 万字符。')
        text = text[:200000]
    if not (re.sub(r'(?m)^【第 \d+ 页】$', '', text) if suffix == '.pdf' else text).strip() and not images:
        raise ValueError('没有提取到可读文字或图片')
    return {'name':Path(name).name,'text':text,'images':images,'pages':pages,'warnings':warnings}


def identity(document):
    """Identify content, so a new file with the same name cannot inherit old context."""
    digest = hashlib.sha256()
    for value in [str(document.get('text', ''))[:200000], *document.get('images', [])[:2]]:
        digest.update(str(value).encode())
        digest.update(b'\0')
    return digest.hexdigest()


def retrieval_question(document, question, previous):
    if len(question) > 45 or not re.search(r'继续|详细|具体|为什么|它|这个|其中|那|再解释|举例|简短', question):
        return question
    if PAGE_SELECTOR.search(question) or CHARACTER_SELECTOR.search(question):
        return question
    row = next((r for r in previous if r['role'] == 'user'), None)
    if row is None:
        return question
    try:
        meta = json.loads(row['attachment'] or '{}')
        if meta.get('id') == identity(document):
            return str(meta.get('query', ''))[:500] + '\n' + question
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        pass
    return question


def conversation_history(document, previous):
    """A different attachment must not supply old file facts to the current one."""
    current = identity(document)
    for row in previous:
        if row['role'] != 'user':
            continue
        try:
            meta = json.loads(row['attachment'] or '{}')
            if meta.get('id'):
                return previous if meta['id'] == current else []
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            continue
    return previous


def _page_excerpts(text, markers, requests, question, budget):
    bodies = {}
    for i, marker in enumerate(markers):
        end = markers[i+1].start() if i+1 < len(markers) else len(text)
        bodies[int(marker.group(1))] = text[marker.end():end].strip()
    selected, notices = {}, []
    for match in requests:
        start = int(match.group(1))
        end = int(match.group(2) or start)
        if start < 1 or end < start:
            notices.append('【页码范围无效，请输入从小到大的正整数页码】')
            continue
        available = [n for n in bodies if start <= n <= end]
        if len(available) < end - start + 1:
            if start == end:
                notices.append(f'【第 {start} 页未包含在已提取文字中】')
            else:
                notices.append(f'【第 {start}—{end} 页中有页码未包含在已提取文字中】')
        for n in available:
            selected[n] = bodies[n]
    sections = []
    for n, body in selected.items():
        sections.append(f'【第 {n} 页，已提取正文】\n{body}' if body else f'【第 {n} 页未提取到文字】')
    full = '\n'.join(notices + sections)
    if len(full) <= budget:
        return full
    # Keep smaller pages intact and share the remaining space among longer pages.
    remaining = budget - sum(map(len, notices)) - max(0, len(notices) + len(sections) - 1)
    if selected and remaining // len(selected) < 30:
        notices.append('【所选页数超过本轮空间，请缩小页码范围】')
        return '\n'.join(notices)[:budget]
    slots = len(sections)
    numbers = list(selected)
    for i in sorted(range(slots), key=lambda i: len(sections[i])):
        allowance = remaining // slots
        if len(sections[i]) > allowance:
            n = numbers[i]
            label = f'【第 {n} 页，部分文字】\n'
            snippet = memory_engine.excerpt(selected[n], question, max(1, allowance-len(label)-2))
            sections[i] = (label + snippet)[:allowance]
        remaining -= len(sections[i])
        slots -= 1
    return '\n'.join(notices + sections)[:budget]


def excerpts(document, question, budget=2000):
    text = str(document.get('text',''))[:200000]
    # PDFRead preserves page markers. Honour explicit page requests before ranking.
    requested_pages = list(PAGE_SELECTOR.finditer(question))
    requested = requested_pages[-1] if requested_pages else None
    pages = list(re.finditer(r'(?m)^【第 (\d+) 页】$', text))
    last_range = list(CHARACTER_SELECTOR.finditer(question))
    if requested and pages and (not last_range or requested.start() > last_range[-1].start()):
        return _page_excerpts(text, pages, requested_pages, question, budget)
    # Explicit ranges allow every retained character to be read without ranking gaps.
    if last_range:
        start_text, end_text = last_range[-1].groups()
        start, end = int(start_text), int(end_text) if end_text else len(text)
        if start < 1 or end < start or start > len(text):
            return '【字符范围无效或超出已提取正文】'
        end = min(end, len(text))
        content_budget = max(0, budget - 120)
        stop = min(end, start - 1 + content_budget)
        if stop < start:
            return '【本轮剩余空间不足，无法传入所选正文】'[:budget]
        continuation = f'；下次可从第 {stop + 1} 字符继续' if stop < len(text) else '；已到正文末尾'
        return (f'【正文第 {start}—{stop} 字符，共 {len(text)} 字符{continuation}】\n'
                + text[start-1:stop])[:budget]
    label = f'【已提取正文全文，共 {len(text)} 字符】\n'
    if len(label) + len(text) <= budget:
        return label + text
    chunks = [text[i:i+900] for i in range(0,len(text),750)]
    keys = set(memory_engine.terms(question).split())
    ranked = sorted(enumerate(chunks),key=lambda x:len(keys & set(memory_engine.terms(x[1]).split())),reverse=True)
    # A request to summarize needs coverage of the whole document, not only the opening.
    if any(word in question for word in ['总结','概括','摘要']) and len(chunks)>3:
        count = min(len(chunks), max(3, budget // 900))
        selected = sorted({round(i * (len(chunks)-1) / (count-1)) for i in range(count)})
    else:
        selected = sorted(i for i,_ in ranked[:max(3, budget // 900)])
    per_chunk = max(1, (budget - 100) // max(1,len(selected)))
    selected_text = '\n\n'.join(f'【文档片段 {i+1}/{len(chunks)}】\n{memory_engine.excerpt(chunks[i],question,per_chunk)}' for i in selected)
    return selected_text[:budget]
