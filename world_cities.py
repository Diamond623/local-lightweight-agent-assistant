"""Offline international forecast locations.

world_cities.tsv: CC BY 4.0 GeoNames, https://www.geonames.org/ (cities15000,
2026-12-25). Selected populated places outside the domestic forecast directory;
simplified Chinese names, curated aliases and priority added. Columns: country
code, latitude, longitude, IANA zone, preferred destination, aliases.
https://creativecommons.org/licenses/by/4.0/
"""
from functools import lru_cache
from pathlib import Path
import re

import weather_stations

_COUNTRIES = {
    'US':'美国|美國|United States|USA|United States of America',
    'CA':'加拿大|Canada', 'MX':'墨西哥|Mexico',
    'RU':'俄罗斯|俄国|俄羅斯|Russia|Russian Federation', 'GB':'英国|英格兰|英國|UK|Britain|United Kingdom',
    'FR':'法国|法國|France', 'ES':'西班牙|Spain', 'DE':'德国|德國|Germany',
    'IT':'意大利|义大利|Italy', 'NL':'荷兰|Netherlands', 'BE':'比利时|Belgium',
    'AT':'奥地利|Austria', 'CH':'瑞士|Switzerland', 'NO':'挪威|Norway',
    'FI':'芬兰|Finland', 'SE':'瑞典|Sweden', 'DK':'丹麦|Denmark', 'IS':'冰岛|Iceland',
    'UA':'乌克兰|Ukraine', 'PL':'波兰|Poland', 'CZ':'捷克|Czechia', 'GR':'希腊|Greece',
    'PT':'葡萄牙|Portugal', 'IE':'爱尔兰|Ireland', 'HU':'匈牙利|Hungary',
    'JP':'日本|Japan', 'KR':'韩国|韓國|南韩|South Korea|Korea', 'KP':'朝鲜|North Korea',
    'SG':'新加坡|Singapore', 'TH':'泰国|Thailand', 'VN':'越南|Vietnam',
    'ID':'印度尼西亚|印尼|Indonesia', 'PH':'菲律宾|Philippines', 'MY':'马来西亚|Malaysia',
    'IN':'印度|India', 'PK':'巴基斯坦|Pakistan', 'TR':'土耳其|Turkey|Türkiye',
    'AE':'阿联酋|UAE|United Arab Emirates', 'SA':'沙特|沙特阿拉伯|Saudi Arabia',
    'IL':'以色列|Israel', 'QA':'卡塔尔|Qatar', 'IR':'伊朗|Iran',
    'AU':'澳大利亚|澳洲|Australia', 'NZ':'新西兰|纽西兰|New Zealand',
    'EG':'埃及|Egypt', 'KE':'肯尼亚|Kenya', 'ZA':'南非|South Africa', 'MA':'摩洛哥|Morocco',
    'BR':'巴西|Brazil', 'AR':'阿根廷|Argentina', 'CL':'智利|Chile', 'PE':'秘鲁|Peru',
    'CO':'哥伦比亚|Colombia', 'CU':'古巴|Cuba', 'MN':'蒙古国|蒙古|Mongolia',
}


def _key(s):
    return re.sub(r'[\s,，.·-]+','',s).casefold()


_COUNTRY_KEYS = sorted(((_key(alias),cc) for cc,aliases in _COUNTRIES.items()
                        for alias in aliases.split('|')), key=lambda r:-len(r[0]))


@lru_cache(maxsize=1)
def _index():
    index = {}
    with Path(__file__).with_suffix('.tsv').open(encoding='utf-8') as rows:
        for line in rows:
            cc,lat,lon,zone,priority,aliases = line.rstrip('\n').split('\t')
            names = aliases.split('|')
            record = (cc, priority, (names[0],float(lat),float(lon),zone))
            for name in {_key(n) for n in names}:
                index.setdefault(name,[]).append(record)
    return index


def lookup(text):
    """Return (label, latitude, longitude, zone) for a unique place, or None."""
    if not isinstance(text,str) or not 2 <= len(text) <= 72:
        return None
    key = _key(text)
    if len(key)<2 or weather_stations.known(key):
        return None
    index = _index()
    rows = index.get(key)
    if not rows and key.endswith('市'):
        rows = index.get(key[:-1])
    if not rows:
        for prefix,cc in _COUNTRY_KEYS:
            if key.startswith(prefix):
                city = key[len(prefix):].removeprefix('的')
            elif key.endswith(prefix):
                city = key[:-len(prefix)]
            else:
                continue
            candidates = index.get(city) or index.get(city.removesuffix('市'),())
            rows = [r for r in candidates if r[0]==cc]
            if rows:
                break
    if not rows:
        return None
    if len(rows)>1:
        rows = [r for r in rows if r[1]=='1']
    return rows[0][2] if len(rows)==1 else None


def known(text):
    return lookup(text) is not None
