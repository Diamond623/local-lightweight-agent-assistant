"""Location-specific forecasts. Only public city coordinates leave the device."""
import datetime as dt
import http.client
import json
import math
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

API = 'https://api.open-meteo.com/v1/forecast'
DAYS = ('今天', '明天', '后天')
SLOTS = {'morning': (6, 12, '上午'), 'afternoon': (12, 18, '下午'), 'evening': (18, 24, '晚上')}
SKY = {
    0:'晴', 1:'大部晴朗', 2:'局部多云', 3:'阴', 45:'雾', 48:'雾凇',
    51:'零星毛毛雨', 53:'毛毛雨', 55:'密集毛毛雨', 56:'冻毛毛雨', 57:'冻毛毛雨',
    61:'小雨', 63:'中雨', 65:'大雨', 66:'冻雨', 67:'冻雨', 71:'小雪', 73:'中雪',
    75:'大雪', 77:'雪粒', 80:'阵雨', 81:'阵雨', 82:'强阵雨', 85:'阵雪', 86:'强阵雪',
    95:'雷暴', 96:'雷暴伴冰雹', 99:'强雷暴伴冰雹',
}


def fetch(url):
    req = urllib.request.Request(url, headers={'User-Agent':'AuroraLocal/9.46', 'Accept':'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=6) as response:
            if response.url.split('?')[0] != API:
                return {}
            data = json.loads(response.read(128000))
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError, EOFError, RecursionError, http.client.HTTPException):
        return {}


def _number(value, low=-100, high=65):
    return type(value) in (float,int) and low <= value <= high


def _near(data, lat, lon):
    a, b = data.get('latitude'), data.get('longitude')
    if not _number(a,-90,90) or not _number(b,-180,180):
        return False
    delta = (b - lon + 180) % 360 - 180
    return math.hypot(a-lat, delta * math.cos(math.radians(lat))) < 0.5


def _rows(data, key):
    block, units = data.get(key), data.get(key+'_units')
    if not isinstance(block,dict) or not isinstance(units,dict):
        return
    times = block.get('time')
    if not isinstance(times,list):
        return
    for i, timestamp in enumerate(times):
        if not isinstance(timestamp,str):
            continue
        row = {}
        for k, values in block.items():
            if not isinstance(values,list) or len(values) != len(times):
                continue
            if k.startswith('temperature_') and units.get(k) != '°C':
                continue
            if k.startswith('precipitation_') and units.get(k) != '%':
                continue
            row[k] = values[i]
        yield timestamp, row


def _sky(code):
    return SKY.get(code, '') if type(code) is int else ''


def _span(low, high):
    return f'{low:g}～{high:g}℃' if low != high else f'{low:g}℃'


def _rain(probability, sky):
    wet = any(c in sky for c in '雨雪雷雹')
    if _number(probability,0,100):
        return f'最高降水概率 {probability:g}%。' + ('出门带把伞吧。' if wet or probability >= 40 else '')
    return '出门带把伞吧。' if wet else ''


def _current(data, local):
    row, units = data.get('current'), data.get('current_units')
    if not isinstance(row,dict) or not isinstance(units,dict):
        return '', None
    try:
        stamp = dt.datetime.fromisoformat(row['time'])
    except (TypeError, KeyError, ValueError):
        return '', None
    if stamp.tzinfo is not None or stamp.date()!=local.date():
        return '', None
    age = (local.replace(tzinfo=None) - stamp).total_seconds()
    temp = row.get('temperature_2m')
    if not -300 <= age <= 5400 or not _number(temp) or units.get('temperature_2m') != '°C':
        return '', None
    sky = _sky(row.get('weather_code'))
    feels = row.get('apparent_temperature')
    text = f'{stamp:%H:%M} {sky}，约 {temp:g}℃' if sky else f'{stamp:%H:%M} 约 {temp:g}℃'
    if _number(feels,-120,90) and units.get('apparent_temperature') == '°C':
        return text+f'，体感 {feels:g}℃。', feels
    return text+'。', temp


def _daily(data, date, rain):
    for stamp, row in _rows(data,'daily'):
        if stamp != date.isoformat():
            continue
        lo, hi = row.get('temperature_2m_min'), row.get('temperature_2m_max')
        if _number(lo) and _number(hi) and lo<=hi:
            sky = _sky(row.get('weather_code'))
            text = '全天预报' + (sky+'，' if sky else '') + _span(lo,hi)+'。'
            if rain:
                text += _rain(row.get('precipitation_probability_max'),sky)
            return text
    return ''


def _hourly(data, local, date, period, rain):
    start, end, label = SLOTS.get(period,(0,24,'接下来几小时'))
    first = local.replace(tzinfo=None, minute=0, second=0, microsecond=0)
    points = []
    for stamp, row in _rows(data,'hourly'):
        try:
            t = dt.datetime.fromisoformat(stamp)
        except ValueError:
            continue
        if t.tzinfo is not None or t < first or t.minute:
            continue
        if period == 'soon':
            if t >= first + dt.timedelta(hours=3):
                continue
        elif t.date() != date or not start <= t.hour < end:
            continue
        temp = row.get('temperature_2m')
        if _number(temp):
            points.append((t, temp, _sky(row.get('weather_code')), row.get('precipitation_probability')))
    if not points:
        return '', None
    temps = [p[1] for p in points]
    skies = list(dict.fromkeys(p[2] for p in points if p[2]))
    probs = [p[3] for p in points if _number(p[3],0,100)]
    hours = '、'.join(p[0].strftime('%H:%M') for p in points)
    if len(points)>1 and all(b[0]-a[0] == dt.timedelta(hours=1) for a,b in zip(points,points[1:])):
        hours = f'{points[0][0]:%H:%M}–{points[-1][0]:%H:%M}'
    text = f'{label} {hours} ' + ('、'.join(skies)+'，' if skies else '') + _span(min(temps),max(temps))+'。'
    if rain:
        text += _rain(max(probs,default=None), ''.join(skies))
    return text,min(temps)


def report(place, request, now, clothing):
    name, lat, lon, zone = place
    day, period = request['day'], request['period']
    try:
        tz = ZoneInfo(zone)
    except (ZoneInfoNotFoundError,ValueError):
        return f'{name}的当地时区暂时无法确认。', None
    params = dict(latitude=lat, longitude=lon, timezone=zone, forecast_days=3,
                  current='temperature_2m,apparent_temperature,weather_code',
                  hourly='temperature_2m,weather_code,precipitation_probability',
                  daily='temperature_2m_max,temperature_2m_min,weather_code,precipitation_probability_max')
    url = API+'?'+urllib.parse.urlencode(params)
    data = fetch(url)
    local = (now or dt.datetime.now(dt.timezone.utc)).astimezone(tz)
    date = local.date()+dt.timedelta(days=day)
    missing = f'暂时没查到{name}当地{date:%m月%d日}可核实的预报。'
    if not _near(data,lat,lon) or data.get('timezone') != zone:
        return missing,None
    current, temp = _current(data,local) if not day and period in ('now','soon') else ('',None)
    daily = _daily(data,date,request['rain'] and period not in SLOTS and period!='soon')
    if period in SLOTS or period == 'soon':
        hourly, point_temp = _hourly(data,local,date,period,request['rain'])
        if not (hourly or current or daily):
            return missing,None
        body = current + (hourly or '没有对应时段的逐小时预报。'+daily)
        temp = point_temp if hourly else temp
    else:
        if not (current or daily):
            return missing,None
        body = (current or ('暂时没有最新气温。' if period=='now' else '')) + daily
    if request['clothes'] and temp is not None:
        body += clothing(temp)
    if name in request['city'] and len(request['city']) > len(name):
        name = request['city']
    text = f'{name}当地{DAYS[day]}（{date.month}月{date.day}日）'+body
    return text, {'title':'Open-Meteo · '+name, 'url':url, 'read':True, 'snippet':text}
