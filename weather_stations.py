"""Offline China Weather station names, not a geocoder or a forecast cache.

weather_stations.tsv: province, city, station, code; extracted 2026-12-25 from
https://j.i8tq.com/weather2020/search/city.js (中国天气网).
"""
from functools import lru_cache
from pathlib import Path


_SPECIAL = {
    '北京': '市', '上海': '市', '天津': '市', '重庆': '市',
    '香港': '特别行政区', '澳门': '特别行政区',
    '广西': '壮族自治区', '新疆': '维吾尔自治区', '宁夏': '回族自治区',
    '内蒙古': '自治区', '西藏': '自治区',
}


@lru_cache(maxsize=1)
def _index():
    names = {}
    with Path(__file__).with_name('weather_stations.tsv').open(encoding='utf-8') as rows:
        for row in rows:
            province, city, name, code = row.rstrip('\n').split('\t')
            keys = [name]
            if len(name) > 2 and name.endswith(('市', '县', '区')):
                keys.append(name[:-1])
            if name == '浦东新区':
                keys.append('浦东')
            for key in keys:
                names.setdefault(key, []).append((province, city, name, code))
    return names


def _prefixes(province, city, name):
    provinces = ('', province, province + _SPECIAL.get(province, '省'))
    if province in ('北京', '上海', '天津', '重庆', '香港', '澳门'):
        return ('',) if city == name else provinces
    cities = ('',) if city == name else ('', city, city + '市')
    return {p + c for p in provinces for c in cities}


def lookup(text):
    """Return (code, original station name, disambiguated label) for exact matches."""
    if not isinstance(text, str) or len(text) > 60:
        return []
    text = ''.join(text.split())
    if not text or text == '海南':  # The province, Qinghai prefecture and Wuhai district overlap.
        return []
    index = _index()
    matches = {}
    for suffix in ('', text[-1]) if text.endswith(('市', '区', '县')) else ('',):
        base = text.removesuffix(suffix)
        for cut in range(len(base) - 1):
            for province, city, name, code in index.get(base[cut:], ()):
                if suffix in ('区', '县') and name == city:
                    continue
                if base[:cut] not in _prefixes(province, city, name):
                    continue
                label = province + (city if city != province else '') + (name if name != city else '')
                # Prefer the city itself over districts elsewhere (西安), but
                # respect a literal county name such as 承德县 before stripping 县.
                priority = (name == city, not suffix and base[cut:] == name)
                matches.setdefault(code, (priority, name, label))
    best = max((v[0] for v in matches.values()), default=None)
    return [(code, name, label) for code, (rank, name, label) in matches.items() if rank == best]


def known(text):
    return bool(lookup(text))
