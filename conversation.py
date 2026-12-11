"""Task routing, explicit memories and bounded local conversation context."""
import json
import re
import websearch
import weather


RESPONSE_STYLE = (
    '\n你是 Aurora，默认用自然、清楚的中文和对方交谈。身份和能力照实说明。'
    '顺着对方这一句话的用意回答。留意一两个真正要紧的细节，只依据对方说过的事理解处境。'
    '分享喜事时，回应这件值得高兴的小事就够了，除非用户开口求教，否则不追加养护、改进或下一步建议；倾诉或怀念时，给对方说下去的空间。'
    '对方说只想聊聊、暂时不要建议，就尊重这个选择。简短回应也可以，不必在结尾总加一个问题。'
    '感受拿不准时，留些余地。别替对方诊断、概括人生，或声称自己也有相同经历。'
    '对方纠正你时，按新说法接着聊；若是你理解错了，简短承认并给出修正。'
    '给建议时核对此前已经发生的事，建议须在对方现在的条件下能做到。对方明确要建议、代码、改写或答案时，直接交付，请求决定语气、篇幅和格式。'
    '若有几种选择，讲清取舍；只在缺少关键信息时提一个具体问题。'
    '当事实或工具结果不足时讲明限度。只在谈及出行且有对应地点、日期和可靠天气资料时给生活提醒；目的地不能当作用户所在地。'
)


def clean(text):
    return re.sub(r'[\s，。？！?！!,.：:]', '', text)


def remember_command(question):
    if re.fullmatch(r'(?:请你?|麻烦)?(?:帮我)?记住(?:这件事|这一点)?[：:\s，,]*', question.strip()):
        raise ValueError('请在“记住：”后填写希望长期保存的内容。')
    match = re.fullmatch(r'(?:请你?|麻烦)?(?:帮我)?记住(?:这件事|这一点)?[：:\s，,]*(.+)', question.strip(), re.S)
    if not match:
        return None
    text = match.group(1).strip()
    if not text or text.startswith(('了吗', '吗', '我说过什么', '什么', '哪些', '不要')) or text.endswith(('吗', '吗？', '了吗', '？', '?')):
        return None
    if len(text) > 500:
        raise ValueError('长期记忆每条最多 500 字，请精简后再保存。')
    return text


def local_task(question):
    """An explicit writing/learning action can follow a polite or recipient prefix."""
    text=clean(question)
    prefixes=('可不可以','能不能','麻烦你','请你','帮忙','劳驾','麻烦','可以','请','你','您','能','先','再','也')
    # Consume prefixes deterministically; repeated optional regex alternatives
    # can backtrack exponentially on long non-task inputs.
    while text:
        prefix=next((p for p in prefixes if text.startswith(p)),None)
        if prefix is None:break
        text=text[len(prefix):]
    action=r'(?:写|创作|续写|润色|改写|翻译|解释|讲解|教我|推导|证明|计算|解题|编写|调试|纠错)'
    recipient=r'(?:(?:给|为|帮)[\w\u3400-\u9fff·-]{1,20}?)?'
    return bool(re.match('^'+recipient+action,text)
                or re.match(r'^把.{1,80}?(?:改写|润色|翻译|改成|写成|整理成)',text))



def route(question, online, attachment=False, previous=()):
    text = clean(question)
    # The checkbox grants permission, not an instruction to search.
    if re.search(r'不要(?:再)?(?:联网|上网|搜索)|不用(?:联网|上网|搜索)|别(?:去|再)?(?:联网|上网|搜索)|不(?:联网|上网|搜索)|不需要(?:联网|上网|搜索)|仅用本地|只用本地', text):
        return 'attachment' if attachment else 'local'
    if re.fullmatch(r'(?:以后|接下来|之后|今后|请)?你?(?:回答|说话|回复|语气|表达|风格)(?:能不能|尽量|不要那么|别那么|要|得|更|用|像)?(?:自然|简短|简洁|详细|温柔|Claude|claude|口语化)(?:一点|一些|点|些)?',text):
        return 'local'
    if re.fullmatch(r'(?:hi|hello|hey|thanks|thankyou)',text,re.I):
        return 'local'
    if re.fullmatch(r'(?:你好|您好|嗨|哈喽|早上好|中午好|下午好|晚上好|早安|晚安|谢谢|多谢|好的)(?:呀|啊|呢|哦|啦|哇)?',text):
        return 'local'
    if re.fullmatch(r'你(?:还)?(?:认识|记得|了解)我(?:吗|么)?',text):
        return 'local'
    if attachment and not re.search(r'联网|上网|搜索|查证|核实', text):
        return 'attachment'
    if re.fullmatch(r'(?:请)?(?:继续|接着说|展开讲讲|详细一点|具体一点|详细说说|简短一点|再简短些|换个说法|整理成表格|用表格列出|翻译成英文|翻译成中文|再解释一下|为什么|为什么呢|怎么理解|这是什么意思|举个例子|再举个例子|能举个例子吗|这一步怎么来的)', text):
        return 'transform'
    if not online or weather.conversation_only(question):
        return 'local'
    if re.search(r'搜索|搜一下|搜一搜|搜搜|查一下|查查|查询|查找网页|查证|核实|(?:联网|上网)(?:查|搜|核实|找)|https?://', question):
        return 'search'
    if re.search(r'(?:以后|今后|之后|接下来|我让你|请|你要|你可以|你就|希望你|麻烦你).{0,20}(?:叫我|称呼我)|^(?:叫我|称呼我|我的称呼)',text):
        return 'local'
    if re.search(r'你.*(?:记得|知道).*(?:我是谁|我叫什么|我的名字)|你对我了解|你了解我|我(?:是谁|叫什么|叫|喜欢|的名字|的称呼|的专业|的目标|的偏好|的习惯|的兴趣|的学校|的研究方向|的学习进度|之前|以前|上次|学到)|还记得我|关于我的记忆', text):
        return 'local'
    if re.match(r'(?:请|帮我|请帮我)?(?:翻译|润色|改写|总结|概括)(?:一下)?(?:下面|以下|这段|这篇|这份|这张|这句)', text):
        return 'local'
    if re.search(r'最新|实时|热搜|股价|汇率|航班|赛程',text):
        return 'search'
    if local_task(question):
        return 'local'
    if re.search(r'当地|本地|附近|我这里|我这边|当前位置|所在城市|周边|这附近',text) and re.search(r'天气|气温|降水|新闻|路况|交通|餐厅|吃什么|好吃|景点|有什么|有哪些|怎么去|营业|活动|推荐',text):
        return 'search'
    if re.search(r'什么是|是什么|为什么|如何形成|原理|含义|怎么理解|怎么写',text) and not re.search(r'今天|明天|后天|当前|现在|最近|近期',text):
        return 'local'
    if weather.request_for(question,planning_history(previous)):
        return 'search'
    if re.search(r'天气|气温|降水|新闻|简报|热榜|营业时间|门票|路况|余票', text):
        return 'search'
    if re.search(r'.{2,}(?:有哪些景点|有什么景点|有什么好吃的|美食推荐|旅游攻略|住宿推荐|怎么去)',text):
        return 'search'
    if previous:
        sources,meta=source_context(previous)
        if sources and (followup_question(question,previous)!=question or
                        (meta.get('weather') and weather.request_for(question,planning_history(previous)))):
            return 'search'
    if re.search(r'代码|报错|函数|数组|指针|方程|求导|积分|逻辑题|这道题|什么是|原理是什么', text):
        return 'local'
    if re.fullmatch(r'[\d\s+*/%=().×÷−-]+', question):
        return 'local'
    if re.fullmatch(r'你.*(?:是谁|什么模型|哪个模型|什么名字|叫什么|谁开发|哪个公司|什么功能|做什么)|你好|您好|谢谢|好的|你还记得我吗', text):
        return 'local'
    return 'local'


def source_context(previous):
    row = next((r for r in previous if r['role'] == 'assistant'), None)
    if row is None:
        return [], {}


    try:
        sources = json.loads(row['sources'] or '[]')
        if not isinstance(sources, list):
            return [], {}
        meta = sources[0].get('_aurora', {}) if sources else {}
        if not meta and sources:
            user=next((r for r in previous if r['role']=='user'),None)
            raw=user['content'] if user is not None else ''
            # Old versions did not store query metadata. Restore only a literal
            # user place confirmed by the actual saved weather-page title.
            if len(raw)<=100 and not re.search(r'模型|原理|算法|研究',raw) and '天气' in sources[0].get('title',''):
                candidate=weather.request_for(raw,[{'role':'assistant','content':weather.CLARIFY}])
                place=candidate.get('city') if candidate else None
                if place and place in raw and websearch.place_matches(sources[0]['title'],place):
                    day=candidate['day']
                    meta={'query':place+' '+['今天','明天','后天'][day]+'天气','places':[place],'weather':True,'day':day,'legacy':True}
                    sources=[dict(source,_aurora=meta) for source in sources]
        return (sources, meta) if isinstance(meta, dict) else ([], {})
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        return [], {}


def planning_history(previous):
    _,meta=source_context(previous)
    if not meta.get('weather') or not isinstance(meta.get('query'),str):
        return previous
    result=[dict(row) for row in previous]
    user=next((row for row in result if row['role']=='user'),None)
    if user is not None:
        user['content']=meta['query'][:600]
    return result


def followup_question(question, previous):
    sources, meta = source_context(previous)
    places = meta.get('places', [])
    if not sources or not isinstance(places, list) or not places:
        return question
    if any(not isinstance(p, str) or not 2 <= len(p) <= 60 or p not in meta.get('query', '') for p in places):
        return question
    text = clean(question)
    if re.fullmatch(r'(?:那边|那里|当地|这里|附近)?(?:有什么景点|有哪些景点|有什么好吃的|美食推荐|美食呢|旅游景点呢|交通怎么样|怎么去|需要注意什么|住宿推荐|玩几天合适)',text):
        return ' '.join(places)+' '+text
    if not meta.get('weather'):
        return question
    if re.fullmatch(r'(?:那)?(?:今天|明天|后天)(?:呢|怎么样|天气呢|天气怎么样)?', text):
        day = next(day for day in ('今天', '明天', '后天') if day in text)
        return ' '.join(places) + ' ' + day + '天气'
    if re.fullmatch(r'(?:那)?(?:会下雨吗|下不下雨|需要带伞吗|要带伞吗|降水概率呢)', text):
        day = meta.get('day', 0)
        day = day if day in (0, 1, 2) else 0
        return ' '.join(places) + ' ' + ['今天', '明天', '后天'][day] + '天气 降水概率 要带伞吗'
    return question


def web_preferences(recalled):
    result = []
    for row in recalled:
        if row['kind'] != 'note':
            continue
        clauses = re.split(r'[，。；;\n]', row['content'])
        kept = [c for c in clauses if re.search(r'称呼|叫我|用中文|用英文|简短|详细|分步骤|一步一步|回答风格|不要表格', c)
                and not re.search(r'天气|气温|降水|湿度|℃|°|\d{4}[-/年]', c)]
        if kept:
            result.append(dict(row, content='；'.join(kept)))
    return result


def history(previous, budget, question):
    selected = []
    remaining = max(0, budget)
    for index, row in enumerate(previous):
        if remaining <= 0:
            break
        limit = min(3500 if not selected else 1400, remaining)
        if row['role'] == 'assistant' and index + 1 < len(previous):
            preceding = previous[index + 1]
            if preceding['role'] == 'user':
                # Leave room for the words this reply was responding to.
                reserve = min(len(preceding['content']), 350, (remaining + 1) // 2)
                limit = min(limit, remaining - reserve)
        if limit < len(row['content']) and limit < 40:
            break
        text = row['content']
        if len(text) > limit:
            tail = not selected and clean(question) in ('继续', '接着说')
            text = ('【较早部分省略】' + text[-max(1, limit - 12):]) if tail else text[:max(0, limit - 12)] + '【较长内容已截取】'
        selected.append({'role': row['role'], 'content': text})
        remaining -= len(text)
    selected.reverse()
    while selected and selected[0]['role'] != 'user':
        selected.pop(0)
    return selected
