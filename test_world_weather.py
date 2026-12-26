import datetime as dt
import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import weather
import web_weather
import world_weather

NOW = dt.datetime(2026,12,31,22,15,tzinfo=dt.timezone.utc)


def fixture(url):
    params = parse_qs(urlsplit(url).query)
    zone = params['timezone'][0]
    local = NOW.astimezone(ZoneInfo(zone))
    return dict(latitude=float(params['latitude'][0]), longitude=float(params['longitude'][0]),
                timezone=zone, current_units={'temperature_2m':'°C','apparent_temperature':'°C'},
                current=dict(time=local.strftime('%Y-%m-%dT%H:%M'), temperature_2m=4, apparent_temperature=-2, weather_code=0))


class InternationalForecast(unittest.TestCase):
    def ask(self,question,fetch=fixture,previous=()):
        req=weather.local_request(question,previous)
        with patch.object(world_weather,'fetch',side_effect=fetch), patch.object(web_weather,'fetch',side_effect=AssertionError):
            return web_weather.answer(req,lambda:False,NOW)

    def test_two_dates_one_instant(self):
        text,_,links=self.ask('纽约和莫斯科现在多少度')
        self.assertIn('纽约当地今天（12月31日）17:15',text)
        self.assertIn('莫斯科当地今天（1月1日）01:15',text)
        self.assertIn('体感 -2℃',text)
        self.assertEqual([s['_aurora']['places'] for s in links],[['纽约','莫斯科']]*2)
        for item in links:
            self.assertEqual(urlsplit(item['url']).hostname,'api.open-meteo.com')
            self.assertEqual(set(parse_qs(urlsplit(item['url']).query)),
                             {'latitude','longitude','timezone','forecast_days','hourly','daily','current'})
        previous=[dict(role='assistant',sources=json.dumps(links),content=text)]
        answer,_,_=self.ask('莫斯科呢',previous=previous)
        self.assertNotIn('纽约',answer)

    def test_tomorrow_evening_is_local_and_not_today(self):
        def source(url):
            data=fixture(url)
            data.update(hourly_units={'temperature_2m':'°C','precipitation_probability':'%'},
                        hourly={'time':['2027-01-01T18:00','2027-01-02T18:00','2027-01-02T19:00','2027-01-03T00:00'],
                                'temperature_2m':[40,-7,-6,29], 'weather_code':[0,71,71,0],
                                'precipitation_probability':[5,78,90,14]})
            return data
        text,_,_=self.ask('莫斯科明晚要带伞吗',source)
        self.assertIn('1月2日',text)
        self.assertIn('小雪',text)
        self.assertIn('-7～-6℃',text)
        self.assertIn('90%',text)
        self.assertNotIn('40℃',text)
        self.assertNotIn('体感',text)

    def test_wrong_location_zone_stale_and_bad_units(self):
        for changes in (dict(longitude=0),dict(timezone='Europe/Moscow'),
                        dict(current={'temperature_2m':7,'time':'2026-12-31T07:00'}),
                        dict(current_units={'temperature_2m':'°F'}),dict(current=None)):
            text,_,links=self.ask('纽约天气',lambda url:dict(fixture(url),**changes))
            self.assertNotIn('℃',text)
            self.assertFalse(links)

    def test_partial_failure_has_no_phantom_source(self):
        text,_,links=self.ask('纽约和莫斯科天气',lambda url:{} if 'New_York' in url else fixture(url))
        self.assertNotIn('℃',text.split('\n')[0])
        self.assertEqual(len(links),1)
        self.assertIn('莫斯科',links[0]['title'])
        self.assertTrue(text.endswith('[1]'))

    def test_unknown_and_cancelled_skip_network(self):
        def fail(url):
            self.fail('unexpected request')
        text,_,links=self.ask('圣地亚哥天气',fail)
        self.assertFalse(links)
        self.assertIn('国家',text)
        with patch.object(world_weather,'fetch',side_effect=fail):
            self.assertFalse(web_weather.answer(weather.local_request('纽约天气'),lambda:True)[2])
