"""Read named mainland locations from China Weather's public forecast pages."""
import datetime as dt
import http.client
import json
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import weather
import weather_stations
import world_cities
import world_weather

CST = dt.timezone(dt.timedelta(hours=8))
ROOT = 'https://www.weather.com.cn/'


def fetch(url):
    req = urllib.request.Request(url, headers={'Referer': ROOT, 'User-Agent': 'Mozilla/5.0'})
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            if urllib.parse.urlsplit(response.url).hostname != urllib.parse.urlsplit(url).hostname:
                return ''
            return response.read(750000).decode('utf-8', 'replace')
    except (OSError, ValueError, EOFError, http.client.HTTPException):
        return ''


DAYS = ('今天', '明天', '后天')
SLOTS = {'morning': (6,12,'上午'), 'afternoon': (12,18,'下午'), 'evening': (18,24,'晚上')}


def _valid_page(html, name, now):
    if not re.search(r'<title>\s*'+re.escape(name)+'天气', html):
        return False
    stamp = re.search(r'id="fc_24h_internal_update_time"\s+value="(\d{10})"', html)
    if not stamp:
        return False
    try:
        issued = dt.datetime.strptime(stamp[1], '%Y%m%d%H').replace(tzinfo=CST)
    except ValueError:
        return False
    # Nominal 08/20 forecasts may be published up to two hours early.
    return -dt.timedelta(hours=2) <= now-issued <= dt.timedelta(hours=14)


def forecast(html, name, now, day):
    if not _valid_page(html, name, now):
        return ''
    date = now.date() + dt.timedelta(days=day)
    for block in re.findall(r'<li class="sky skyid[^>]*>(.*?)</li>', html, re.S):
        if not re.search(fr'<h1>0?{date.day}日（(?:今天|明天|后天|周[一二三四五六日])）</h1>',block):
            continue
        sky = re.search(r'class="wea">([\u3400-\u9fff至-]{1,24})</p>',block)
        temp = re.search(r'class="tem">\s*(?:<span>(-?\d{1,2})℃?</span>/)?<i>(-?\d{1,2})℃</i>',block)
        if not sky or not temp:
            continue
        high, low = temp.groups()
        if not -80 <= int(low) <= int(high or low) <= 65:
            continue
        span = f'{low}～{high}℃' if high else f'最低 {low}℃'
        return f'{DAYS[day]}预报{sky[1]}，{span}。'
    return ''


def observation(raw, code, now):
    try:
        item = json.loads(raw.split('=',1)[-1].strip(' ;\n\r'))
        if item['city'] != code:
            return None
        value = float(item['temp'])
        date = item['date'].split('(')[0]
        year = now.year - int(now.month == 1 and date.startswith('12月'))
        stamp = dt.datetime.strptime(str(year)+date+item['time'], '%Y%m月%d日%H:%M').replace(tzinfo=CST)
        if -80 <= value <= 65 and 0 <= (now-stamp).total_seconds() <= 5400:
            return value, stamp.strftime('%H:%M')
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        pass
    return None


def _points(html, name, now, day, period):
    """Use actual timestamps rather than assuming the first slot starts today."""
    if not _valid_page(html, name, now):
        return []
    marker = re.search(r'var\s+hour3data\s*=\s*', html)
    stamp = re.search(r'id="fc_3h_internal_update_time"\s+value="([^"]+)"', html)
    if not marker or not stamp:
        return []
    try:
        issued = dt.datetime.strptime(stamp[1], '%Y-%m-%d %H:%M').replace(tzinfo=CST)
        if not -dt.timedelta(minutes=30) <= now-issued <= dt.timedelta(hours=15):
            return []
        data, _ = json.JSONDecoder().raw_decode(html, marker.end())
    except (ValueError, RecursionError):
        return []
    if not isinstance(data,dict):
        return []
    target = now.date() + dt.timedelta(days=day)
    start, end = SLOTS[period][:2]
    values = {}
    # A night forecast can straddle two days or the end of a month.
    for key in ('1d', '23d', '7d'):
        groups = data.get(key)
        if not isinstance(groups, list):
            continue
        for group in groups:
            for row in group if isinstance(group,list) else [group]:
                if not isinstance(row,str):
                    continue
                m = re.match(r'(\d{1,2})日(\d{1,2})时,[dn]\d{2},([\u3400-\u9fff-]{1,16}),(-?\d{1,2})℃(?:,|$)', row)
                if not m:
                    continue
                date, hour, temp = int(m[1]), int(m[2]), int(m[4])
                if date != target.day or not start <= hour < end or not -80 <= temp <= 65:
                    continue
                if not day and hour < now.hour:
                    continue
                values.setdefault(hour,(temp,m[3]))
    return [(hour,*values[hour]) for hour in sorted(values)]


def _clothing(temp):
    if temp < 10:
        return '挺冷，出门穿厚些。'
    if temp < 18:
        return '有点凉，带件外套吧。'
    return '不太冷。' if temp < 28 else '比较热，穿轻薄些。'


def _domestic(request, cancelled, now):
    city, day, period = request['city'], request['day'], request['period']
    stations = weather_stations.lookup(city)
    if not stations:
        return f'没有唯一匹配到“{city}”。可以补充国家或省市，也可以用英文城市名再试。', '本机目录未匹配，未发送地点。', []
    if len(stations) > 1:
        options = '、'.join(item[2] for item in stations[:5])
        return f'有几个地方都叫“{city}”。你指的是{options}中的哪一个？', '请确认地点，尚未联网。', []
    if cancelled():
        return '', '', []
    code, name, _ = stations[0]
    url = ROOT + 'weather/' + code + '.shtml'
    need_current = not day and period in ('now','soon')
    with ThreadPoolExecutor(2) as pool:
        page = pool.submit(fetch, url)
        current = pool.submit(fetch, 'https://d1.weather.com.cn/sk_2d/'+code+'.html') if need_current else None
    now = now or dt.datetime.now(CST)
    html = page.result()
    daily = forecast(html, name, now, day)
    obs = observation(current.result(), code, now) if current else None
    points = _points(html, name, now, day, period) if period in SLOTS else []
    if not daily and not obs and not points:
        return f'暂时没查到{city}对应时段的新数据，请稍后再试。', '中国天气网未返回可核实的数据。', []
    text = city
    if points:
        text += DAYS[day] + SLOTS[period][2] + '预报：'
        text += '，'.join(f'{hour} 时{sky} {temp}℃' for hour,temp,sky in points) + '。'
        if request['clothes']:
            text += _clothing(min(t for _,t,_ in points))
        wet = any('雨' in sky or '雪' in sky for _,_,sky in points)
    elif period in SLOTS:
        text += DAYS[day] + SLOTS[period][2] + '没有可用的分时数据。' + daily
        wet = False
    else:
        if obs:
            temp, time = obs
            text += f' {time} 实测 {temp:g}℃。'
            if request['clothes'] and period=='now':
                text += _clothing(temp)
        elif need_current:
            text += '暂时没有最新实况。'
        text += daily
        wet = '雨' in daily or '雪' in daily
    if request['rain'] and wet:
        text += '出门记得带伞。'
    elif request['rain'] and points and all(sky in ('晴', '多云', '阴') for _,_,sky in points):
        text += '这些时点没报雨。'
    source = {'title':'中国天气网 · '+city,'url':url if daily or points else ROOT+'weather1d/'+code+'.shtml',
              'read':True,'snippet':text}
    return text, '中国天气网 · 北京时间 '+now.strftime('%m月%d日 %H:%M')+' 查询。', [source]


def answer(request, cancelled, now=None):
    places = weather.destinations(request['city']) or (request['city'],)

    def one(city):
        if cancelled():
            return '', '', []
        if weather_stations.known(city):
            return _domestic(dict(request,city=city), cancelled, now)
        place = world_cities.lookup(city)
        if not place:
            return _domestic(dict(request,city=city), cancelled, now)
        text, source = world_weather.report(place, dict(request, city=city), now, _clothing)
        if source:
            return text, 'Open-Meteo · 按各城市当地时间显示。', [source]
        return text, 'Open-Meteo 未返回可核实的数据。', []

    if len(places) == 2:
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(one, places))
    else:
        results = [one(places[0])]
    intent = {key:request[key] for key in ('city','day','period','rain','clothes')}
    meta = {'weather':True, 'query':request['city']+' '+DAYS[request['day']]+'天气',
            'places':list(places), 'day':request['day'], 'forecast_intent':intent}
    lines, notes, sources = [], [], []
    for text, note, links in results:
        if links:
            sources.append(dict(links[0], _aurora=meta))
            text += f' [{len(sources)}]'
        lines.append(text)
        if note not in notes:
            notes.append(note)
    return '\n\n'.join(lines), ' '.join(notes), sources
