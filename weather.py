"""Recognize local Weather requests and explicit online weather searches."""
import re
import json
import datetime
import urllib.parse
import urllib.request
import weather_stations
import world_cities

CLARIFY = '你想查询哪个城市的天气？请告诉我城市名，例如“成都”或“新加坡”。'

_WEATHER_DISMISSAL = re.compile(
    r'(?:别|不要|不用|不想|不必|先不)(?:再)?(?:查(?:询)?|看|说|谈|聊|问)(?:了|这个|这边的)?天气(?:了)?'
    r'|(?:我)?(?:问|想说|说|想聊|想问)的不是天气'
)
_LISTENING = re.compile(r'只想.{0,8}(?:说说|聊聊|倾诉|分享)|听我说|听我讲|只想有人听')
_REQUEST = re.compile(r'查一下|查查|帮我查|查询|搜一下|搜索|搜搜|天气(?:如何|怎么样|预报呢)|会下雨吗|多少度')


def conversation_only(question):
    """An explicit change away from weather must survive the online checkbox."""
    remaining, dismissals = _WEATHER_DISMISSAL.subn('', question)
    if _REQUEST.search(remaining):
        return False
    return bool(dismissals or _LISTENING.search(question))


def clarification_city(question):
    """Accept a short place-like reply, not an entire sentence as a city name."""
    candidate = question.strip().rstrip(' 。.！!?？')
    match = re.fullmatch(r'(?:我(?:现在)?在|换成|换个|那么|那)?([\u3400-\u9fffA-Za-z· -]{2,40}?)(?:呢|啊|呀|吧)?', candidate)
    if not match:
        return None
    city = match[1].strip()
    if re.search(r'我|你|其实|只是|希望|可不可以|能不能|不想|难过|开心|心情|谢谢|一下|在想|[吗了]', city) or city.startswith('想'):
        return None
    return city


def _known(city):
    return bool(city) and (weather_stations.known(city) or world_cities.known(city))


def destinations(city):
    """Resolve at most two exact catalogue names. Never pass free text as a place."""
    if not isinstance(city, str) or not city or len(city) > 60:
        return ()
    if _known(city):
        return (city,)
    for join in re.finditer(r'以及|还有|和|跟|与|及|、|，|,|\band\b', city, re.I):
        left, right = city[:join.start()].strip(), city[join.end():].strip()
        if _known(left) and _known(right):
            return (left, right)
    # Short, unpunctuated pairs ("纽约莫斯科") are safe only if both parts
    # resolve offline and there is exactly one possible split.
    if re.fullmatch(r'[\u3400-\u9fff]{4,14}', city):
        pairs = [(city[:i],city[i:]) for i in range(2,len(city)-1)
                 if world_cities.known(city[:i]) and world_cities.known(city[i:])]
        if len(pairs) == 1:
            return pairs[0]
    return ()


def forecast_day(text):
    if '后天' in text:
        return 2
    return 1 if '明天' in text or '明晚' in text else 0


def request_for(question,previous):
    if conversation_only(question):
        return None
    clean=re.sub(r'[\s，。？！?！!,.]','',question)
    # Addressing Aurora is not part of the weather question. Natural statements
    # like “今天好冷” still ask about present conditions in this chat context.
    clean=re.sub(r'^(?:Aurora|奥罗拉)[：:，,]*','',clean,flags=re.I)
    if re.fullmatch(r'(?:我这|我这里|我这边|这里|当地|本地|现在|目前|此刻|这儿)*(?:现在|目前|此刻)?(?:气温|温度)?(?:是|有)?多少(?:度|摄氏度)(?:了|啊|呢|吗)?',clean) or re.fullmatch(r'(?:我这|我这里|我这边|这里|当地|本地)?(?:现在|目前|此刻)(?:气温|温度)(?:是|有)?多少(?:度|摄氏度)?(?:了|啊|呢|吗)?',clean):
        return {'city':None,'day':0}
    if re.fullmatch(r'(?:那|那么)?(?:你|请你|帮我|请帮我)?(?:去|再|重新|现在)?(?:定位|获取位置|获取定位)(?:获取|一下|看看|吧|啊|呀|呢|吗)*', clean):
        prior_question=next((r['content'] for r in previous if r['role']=='user'), '')
        prior_request=request_for(prior_question, []) if prior_question else None
        if prior_request:
            return {'city':None,'day':prior_request['day']}
        return None
    followup=bool(previous and previous[0]['role']=='assistant' and previous[0]['content']==CLARIFY)
    prior=next((r['content'] for r in previous if r['role']=='user'),'')
    weather_context=followup or '天气' in prior or bool(re.search(r'(?:今天|今晚|明天|明晚|后天|现在).{0,6}(?:冷|热|下雨|带伞|添衣)',prior))
    stated_city=re.fullmatch(r'我(?:现在)?在([\u3400-\u9fffA-Za-z·-]{2,24})',clean)
    if weather_context and stated_city:
        city = clarification_city(question)
        if destinations(city):
            return {'city':city,'day':forecast_day(prior)}
        return None
    if re.fullmatch(r'(?:今天|今晚|明晚|明天|后天|现在|目前|此刻|这里|这儿|本地|当地|我这里|我这边|我这|呢|嘛|么|会|要|需要|出门|不|好|真|太|挺|有点|很|吗|冷|热|下雨|带伞|添衣|加衣服|多穿点|穿外套)+',clean) and re.search(r'冷|热|下雨|带伞|添衣|加衣服|穿外套',clean):
        clean=re.sub(r'呢|嘛|么|会|要|需要|出门|不|好|真|太|挺|有点|很|吗|冷|热|下雨|带伞|添衣|加衣服|多穿点|穿外套','',clean)+'天气'
    # Plain short Chinese text is not evidence of a location. Implicit weather
    # followups must look like an ellipsis; a bare city is accepted only after
    # our explicit city clarification.
    bare_place=bool(re.fullmatch(r'(?:那|那么|换成|换个)?[\u3400-\u9fffA-Za-z·-]{2,24}(?:呢|啊|呀)',clean)
                    or re.fullmatch(r'(?:那|那么|换成|换个)[\u3400-\u9fffA-Za-z·-]{2,24}',clean))
    if re.search(r'写|创作|润色|改写|翻译|解释|讲解|推导|证明|计算|解题|编写|调试|纠错|介绍|总结|推广|广告|文案',clean):
        return None
    if weather_context and bare_place and destinations(clarification_city(clean)):
        followup=True
    if followup and '天气' not in clean and not clarification_city(question):
        return None
    if not followup and ('天气' not in clean or any(w in clean for w in ['模型','原理','算法','代码','预测方法'])):
        return None
    if followup and any(w in clean for w in ['不用','不查','算了','谢谢']):return None
    day_text=prior if followup and not any(w in clean for w in ['今天','今晚','明天','明晚','后天','现在']) else clean
    day=forecast_day(day_text)
    if any(w in clean for w in ['昨天','上周','去年','下周','未来一周','一周']):
        return None
    city=re.sub(r'请帮我|帮我|帮忙|请问|查询一下|查询|查一下|看看|查查|告诉我|一下|现在|目前|此刻|今天|今晚|明晚|明天|后天|天气预报|天气情况|天气|怎么样|如何|好不好|好吗|温度|降水|预报|情况|的','',clean).strip()
    city=re.sub(r'^(?:那么|那|换成|换个|再查|查)+','',city)
    city=re.sub(r'(?:呢|啊|呀|吧)+$','',city)
    if city in ('这里','这儿','当地','本地','我这','我这里','我这边','这边','附近','我的位置'):
        city=''
    if not city:
        return {'city':None,'day':day}
    if not re.fullmatch(r'[\u3400-\u9fffA-Za-z ·.-]{2,40}',city):return None
    return {'city':city,'day':day}


def current_temperature(city, fetch=None, clock=None):
    """Fresh city-grid estimate, never a thermometer reading or cached chat fact."""
    if not isinstance(city,str) or not re.fullmatch(r'[\u3400-\u9fffA-Za-z ·.-]{2,60}',city):
        raise ValueError('本轮定位城市无效')
    fetch = fetch or (lambda url: json.load(urllib.request.urlopen(
        urllib.request.Request(url,headers={'User-Agent':'AuroraLocal/1.0'}),timeout=9)))
    geo='https://geocoding-api.open-meteo.com/v1/search?'+urllib.parse.urlencode({'name':city,'count':8,'language':'zh','format':'json'})
    matches=fetch(geo).get('results',[])
    match=next((m for m in matches if m.get('name','').casefold()==city.casefold()),None)
    if not match:raise RuntimeError('没有可靠匹配本轮定位城市，无法取得当前气温。')
    url='https://api.open-meteo.com/v1/forecast?'+urllib.parse.urlencode({'latitude':match['latitude'],'longitude':match['longitude'],'current':'temperature_2m','timezone':'auto'})
    data=fetch(url);current=data.get('current') or {};timestamp=current.get('time');value=current.get('temperature_2m')
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not isinstance(timestamp,str):
        raise RuntimeError('天气服务未返回有效的当前温度与时间。')
    zone=datetime.timezone(datetime.timedelta(seconds=int(data.get('utc_offset_seconds',0))))
    observed=datetime.datetime.fromisoformat(timestamp).replace(tzinfo=zone)
    age=(clock() if clock else datetime.datetime.now(datetime.timezone.utc))-observed.astimezone(datetime.timezone.utc)
    if not datetime.timedelta(minutes=-10)<=age<=datetime.timedelta(minutes=90):
        raise RuntimeError('天气数据时间过旧，不能作为当前温度。')
    return {'city':city,'temperature':value,'time':timestamp,'url':url}



# Named destinations use a forecast page when online; local requests use Mac Weather.
# A deliberate web request is scoped to one turn.
_NO_WEB = re.compile(r'(?:不要|不用|别|不必|无需|不需要|禁止|不准|不允许|不)(?:再|去|用|使用|访问|查|看|读|打开)*(?:联网|上网|搜(?:索)?|网页|网络)'
                     r'|(?:只|仅)(?:在|用|看|读|查|使用)?本地|(?:请|^|[，,。])离线(?:查|搜|回答|模式)')
_WEB = re.compile(r'(?:联网|上网|网上|网页|百度|必应|搜索引擎|上网去)(?:搜索|搜一下|搜搜|查一下|查查|查询|查|搜|看一下|看看|找找)?|搜索|搜一下|搜一搜|搜搜|https?://')
_NOT_WEATHER = re.compile(
    r'几点|时差|时区|当地时间|'
    r'为什么|怎么会|为什么会|原理|解释|成因|形成|如何预测|是什么原因|模型|算法|写|编程|代码|翻译|润色|'
    r'文案|推广|广告|比喻|描写|诗|故事|记住|总结|整理|记录|设置|下载|安装|打开|修复|优化|'
    r'胃里|手脚|手冷|脚冷|身体|打冷战|感冒|发冷|冷笑话|冷知识|热爱|冷静|冷淡|制冷|冷战|热量|热水|加热|冷门|冷热水|温度计|角度|经纬度|电费|电量|度电|发烧|体温|水温|室温|屋里|室内|空调|冰箱|烤箱|手机|电脑的?温度|设备温度|硬盘|处理器|芯片|cpu|gpu|'
    r'心里|心冷|心情|难过|感情|态度|冷漠|热情|热搜|热门|我很冷|我好冷|我觉得冷|你冷|你热|怕冷|怕热|'
    r'怎么回事|天气好心情|天气不错|你觉得天气|下雨天|雨天适合|热天适合|冷天适合|我该怎么|怎么做|怎么用|怎么看|怎么办|多少度电|路况|新闻|旅游|景点|餐厅|美食|穿搭攻略|天气预报员|天气应用|天气软件|天气接口|天气数据来源', re.I)
_LOCAL = r'(?:我所在的地方|我的位置|当前位置|我这里|我这边|我这儿|这附近|我这|这里|这儿|这边|附近|本地|当地|外面|室外|户外)'
_TIME = r'(?:实时|现在|目前|此刻|当前|今天|今日|今晚|今早|明早|明晚|明天|后天|早上|上午|中午|下午|傍晚|晚上|夜里|一会儿|等会儿|等下|待会儿|待会|接下来)'
_FOCUS = re.compile(r'天气|气温|温度|体感|多少度|几度|冷|热|凉不凉|降雨|降水|有雨|下雨|下不下雨|下雪|带不带伞|带把伞|带雨伞|带伞|拿伞|穿什么|穿件|穿啥|添衣|加衣|穿外套|多穿|穿厚|穿棉|穿羽绒')
_TIME_REPLY = re.compile(r'(?:那|那么)?'+_TIME+r'+(?:呢|吗|怎么样|如何)?')
_PREFIX = re.compile(r'^(?:(?:Aurora|奥罗拉|那就|再帮我|我想知道|我想问一下|帮我|麻烦你|请你|请问|请|你能不能|你能|给我|告诉我|你知道|看看|看一下|查一查|查查|查一下|查询一下|查询|查下|查|一下|搜一下|搜搜|搜索|用系统|用本机|用电脑|看下|读一下|读取|直接|那)+)', re.I)


def no_web(text):
    return bool(_NO_WEB.search(re.sub(r'\s+', '', text)))


def explicit_web(text):
    return bool(_WEB.search(text) and not no_web(text))


def without_web_prompt(text):
    return _WEB.sub('', text).strip(' ，,。') if explicit_web(text) else text


def local_candidate(text):
    return (len(text) <= 100 and
            bool(_FOCUS.search(text) or re.search(r'\b(?:weather|temperature)\b|呢[？?。!！ ]*$|^(?:我(?:现在)?在|那|明天|后天|今晚|明晚|换成)', text, re.I)
                 or destinations(without_web_prompt(text).strip(' ？?。！!'))))


def _english_weather(text):
    """Translate only a simple weather query with verified location names."""
    text = text.strip(' ?!.')
    when = re.search(r'\s+(now|today|tonight|tomorrow(?: morning| afternoon| evening)?)$', text, re.I)
    if when:
        text = text[:when.start()]
    match = re.fullmatch(r"(?:(?:what(?:'s| is)|how(?:'s| is))\s+(?:the\s+)?)?"
                         r"(?:weather|temperature)\s+(?:in|for)\s+(.+)|(.+?)\s+(?:weather|temperature)", text, re.I)
    if not match:
        return None
    places = destinations(match[1] or match[2])
    if not places:
        return None
    time = {'now':'现在','today':'今天','tonight':'今晚','tomorrow':'明天',
            'tomorrow morning':'明早','tomorrow afternoon':'明天下午','tomorrow evening':'明晚'}
    return '和'.join(places) + (time[when[1].lower()] if when else '') + '天气'


def _simple(text, prior=None):
    if not text or len(text)>100 or conversation_only(text) or _NOT_WEATHER.search(text):
        return None
    question = without_web_prompt(text)
    if re.search(r'\b(?:weather|temperature)\b', question, re.I):
        question = _english_weather(question)
        if not question:
            return None
    clean = _NO_WEB.sub('', re.sub(r'\s+', '', question))
    # Retain a separator between two place names without treating ordinary
    # punctuation ("纽约，今天冷吗") as a second destination.
    if re.search(r'[、，,]', clean):
        pair = _simple(re.sub(r'[、，,]', '和', clean), prior)
        if pair and len(destinations(pair['city'])) == 2:
            return pair
    clean = re.sub(r'[，。？！!?,.：:、]+','', clean)
    if prior:
        clean = re.sub(r'^(?:那边|那里|当地)', '', clean)
        if clean in ('呢','怎么样','如何'):
            return dict(prior)
    clean = _PREFIX.sub('', clean)
    if re.search(r'三角形|内角|外角|直角|圆周角|扇形|夹角|旋转|纬度|酒精|近视|眼镜|显卡|主板|开水|沸点|发热|冷却|散热|摄氏度转|华氏度转', clean):
        return None
    clean = re.sub(r'^(?:咱们这边|咱们这|我这边儿|我这块|我所在位置|我这附近)', '我这里',clean)
    clean = re.sub(r'下不下雨|会不会有雨|会下雨不|要下雨不', '下雨',clean)
    clean = re.sub(r'带不带伞|带把伞|带雨伞','带伞',clean)
    clean = re.sub(r'怎么这么|这么|那么|特别|非常|比较|有多|是不是很|到底|还会|到底有多|要不要穿件|穿件',lambda m:'穿' if '穿' in m[0] else '',clean)
    if '怎么' in clean and not re.search(r'怎么样|怎么穿',clean):
        return None
    if not clean:
        return None
    clean = re.sub(r'^(今天|明天|今晚|现在)我(?=需要|要不要|要穿|出门|要带伞)',r'\1',clean)
    clean = re.sub(r'^这天气也?|^天(?=[好有太真挺冷热])','天气',clean)
    clean = re.sub(r'^(?:你觉得)?我(?=今天穿|现在穿|明天穿|出门穿|要不要|需不需要|需要|要穿|要带伞|该穿)', '', clean)
    clean = re.sub(r'(?<=下雨)了?没$', '吗', clean)
    context = prior
    if prior and _TIME_REPLY.fullmatch(clean):
        clean += '天气'
    elif not _FOCUS.search(clean):
        # Never send an arbitrary short follow-up (a name, task, etc.) as a place.
        if not prior:
            return None
        place = re.sub(_TIME, '', clean).removesuffix('呢')
        if re.fullmatch(_LOCAL, place):
            destination = None
        else:
            destination = place if destinations(place) else clarification_city(place)
            if not destinations(destination):
                return None
        if not re.search(_TIME, clean):
            return dict(prior, city=destination)
        prior = dict(prior, city=destination)
        clean = ''.join(re.findall(_TIME,clean)) + '天气'
    else:
        prior = None
    if re.search(r'昨天|前天|去年|往年|历史|一周|周末|下周|上周|这周|未来\d|[年月日]\d|[0-9]+[号日]|气候|图表|趋势|对比|比较|和.+哪个',clean):
        return None
    # Remove only a weather vocabulary. A residual place must be a short name.
    city = re.sub(_LOCAL+'|'+_TIME, '', clean)
    city = re.sub(r'咋样|会不会|要不要|需不需要|用不用|能不能|有没有|是不是|怎么样|怎么穿|如何|情况|预报|好不好|'
                  r'降水概率|降雨概率|下雨概率|体感温度|穿什么衣服|穿什么|穿啥|穿外套|穿厚点|穿棉衣|穿羽绒服|'
                  r'冷不冷|热不热|凉不凉|下不下雨|有雨|下雨|下雪|降雨|降水|带伞|拿伞|添衣|加衣服|加衣|多穿点|多穿|'
                  r'我出门|出门|出去|该穿|天气|气温|温度|体感|多少摄氏度|多少度|多少|几度|有点|需要|适合|一下|大概|大约|穿厚|穿棉|穿羽绒|天气怎样|怎样|'
                  r'还(?=[冷热])', '',city)
    # Keep 太原、多伦、冷水江 and other names intact before removing particles.
    for candidate in (city, city.rstrip('的还会冷热吗呢啊呀嘛了吧么'), city.lstrip('还会冷热吗呢啊呀嘛了吧么')):
        if destinations(candidate):
            city = candidate
            break
    else:
        city = re.sub(r'[的是否会要有用能不很太好真挺多冷热啊呀吗么嘛呢了吧]', '', city)
    if city and not destinations(city) and (not re.fullmatch(r'[\u3400-\u9fffA-Za-z·-]{2,32}',city) or re.search(r'干嘛|我|你|怎|为啥|这个|这样|还是|觉得|别|让|应该|可以|问题|因为|数据|如果|为什么|事情|东西|时候|是否|喜欢|计算|换算|正常|代表',city)):
        return None
    rain = bool(re.search(r'雨|雪|伞|降水',clean))
    clothes = bool(re.search(r'冷|热|凉|穿|衣',clean))
    day = 2 if '后天' in clean else int(bool(re.search(r'明天|明晚|明早',clean)))
    if context and not day and re.search(r'早上|上午|中午|下午|晚上|夜里|傍晚',clean) and not re.search(r'今|现在|目前|此刻',clean):
        day = context['day']
    if re.search(r'今晚|明晚|晚上|傍晚|夜里',clean):
        period = 'evening'
    elif re.search(r'早上|明早|今早|上午',clean):
        period = 'morning'
    elif re.search(r'下午|中午',clean):
        period = 'afternoon'
    elif day or '预报' in clean or (rain and re.search(r'今天|今日',clean)):
        period = 'day'
    else:
        period = 'soon' if rain else 'now'
    if prior:
        city = prior['city'] or ''
        rain, clothes = prior['rain'], prior['clothes']
        if rain and period=='now':
            period = 'soon'
    # Follow-up weather details retain a named destination, unless the user
    # explicitly returns to the device's location. Do not carry temperatures.
    if context and not prior and not city and not re.search(_LOCAL,clean):
        city = context['city']
        if not re.search(_TIME,clean) and '天气' not in clean:
            day = context['day']
            if context['period'] not in ('now','soon'):
                period = context['period']
    places = destinations(city)
    if len(places) == 2:
        city = '和'.join(places)
    return dict(city=city or None, day=day, period=period, rain=rain, clothes=clothes)


def local_request(text, previous=()):
    if not local_candidate(text):
        return None
    previous_request = None
    # Keep resolved intent across long follow-up chains, never the readings.
    for row in reversed(previous):
        if row['role']=='user':
            previous_request = _simple(row['content'], previous_request)
        elif row['role']=='assistant' and 'sources' in row.keys() and row['sources']:
            try:
                intent = json.loads(row['sources'])[0]['_aurora']['forecast_intent']
                if (isinstance(intent, dict) and destinations(intent['city'])
                        and type(intent['day']) is int and intent['day'] in (0,1,2)
                        and intent['period'] in ('now','day','soon','morning','afternoon','evening')
                        and isinstance(intent['rain'],bool) and isinstance(intent['clothes'],bool)):
                    previous_request = {k:intent[k] for k in ('city','day','period','rain','clothes')}
            except (ValueError, TypeError, AttributeError, IndexError, KeyError):
                pass
    request = _simple(text, previous_request)
    if explicit_web(text) and request:
        # Keep explicitly requested domestic web searches on the existing
        # search path; international requests use the verified city provider.
        if not any(world_cities.known(city) for city in destinations(request['city'])):
            return None
    return request
