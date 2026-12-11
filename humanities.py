"""Local public-domain reading reference for Aurora's response style."""
import functools
import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parent / 'resources' / 'humanities' / 'fushengliuji'
RESPONSE_GUIDANCE = '\n谈生活时，可从对方提到的一件小事说起，用自己的白话表达；引书只在贴题时。'
BOOK = r'(?:浮生六[记記]|沈[复復])'
FOLIOS = ('闺房记乐', '闲情记趣', '坎坷记愁', '浪游记快')
FOLD = str.maketrans('閨記樂閑閒遊復', '闺记乐闲闲游复')


@functools.lru_cache(maxsize=1)
def chapters():
    metadata = json.loads((ROOT / 'sources.json').read_text(encoding='utf-8'))
    return [(item['title'], (ROOT / item['file']).read_text(encoding='utf-8'))
            for item in metadata['chapters']]


def excerpt(question, limit=450):
    """Retrieve an excerpt when the user is discussing the work itself."""
    query = question.translate(FOLD)
    named = [title for title in FOLIOS if title in query]
    if not named and not re.search(BOOK, query):
        return ''
    if re.search(r'(?:不用|不要|别|不想)(?:再)?(?:谈|聊|分析|介绍|引用|讲|讨论)(?:这本书|这部作品|原文|书|《?浮生六记)', query):
        return ''
    # A mention in a personal story is not by itself a request to quote the book.
    discuss = (r'(?:说说|讲讲|介绍|赏析|解读|分析|讲解|引用|摘录|节选|谈谈|读一段|读读).{0,12}' + BOOK +
               r'|' + BOOK + r'.{0,16}(?:[里中]的|原文|哪|怎样|如何|怎么写|讲[了的]|写[了的]|节选|摘录|主题|名句|开头|一句|卷[一二三四五六])')
    if not (named or re.search(discuss, query) or re.fullmatch(r'[《》？?\s]*(?:浮生六记|沈复)[《》？?\s]*', query)):
        return ''
    if re.search(r'(?:卷[五六56]|第[五六56]卷)', query):
        return '\n本地收录《浮生六记》存世前四卷，没有卷五、卷六原文可供引用。'
    requested_volumes = set(re.findall(r'卷([一二三四1234])|第([一二三四1234])卷', query))
    volumes = {part.translate(str.maketrans('1234', '一二三四')) for pair in requested_volumes for part in pair if part}
    query_terms = re.findall(r'[\u3400-\u9fff]+', re.sub(BOOK, '', query))
    terms = {word[i:i + 2] for word in query_terms for i in range(len(word) - 1)}
    candidates = []
    try:
        works = chapters()
    except (OSError, UnicodeError, ValueError, KeyError, TypeError):
        return ''
    for title, text in works:
        normalized_title = title.translate(FOLD)
        if named and not any(name in normalized_title for name in named):
            continue
        if volumes and not any('卷' + volume in title for volume in volumes):
            continue
        for paragraph in text.split('\n\n'):
            paragraph = paragraph.strip()
            if len(paragraph) < 30:
                continue
            normalized = paragraph.translate(FOLD)
            score = sum(2 for term in terms if term in normalized)
            if '芸' in query and '芸' in normalized:
                score += 1
            candidates.append((score, title, paragraph))
    if not candidates:
        return ''
    _, title, paragraph = max(candidates, key=lambda row: row[0])
    return (f'\n本地作品参考：《浮生六记》{title}节选（原文，不是用户资料）：'
            f'{paragraph[:limit]}\n据实际节选回答，节选没有写到的情节不要据此断定。')
