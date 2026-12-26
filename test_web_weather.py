import datetime as dt
import unittest
from unittest.mock import patch
import weather
import web_weather as web

NOW = dt.datetime(2026,12,24,11,tzinfo=web.CST)
PAGE = '''<title>珠海天气预报</title><input id="fc_24h_internal_update_time" value="2026122408"/>
<li class="sky skyid lv2"><h1>24日（今天）</h1><p class="wea">晴</p><p class="tem"><span>20</span>/<i>9℃</i></p></li>'''
OBS = 'var dataSK={"city":"101280701","temp":"17.3","date":"12月24日(星期四)","time":"10:35"}'


class NamedWeather(unittest.TestCase):
    def test_page_and_live(self):
        def fixture(url):
            return OBS if 'sk_2d' in url else PAGE
        with patch.object(web,'fetch',fixture):
            text,_,sources=web.answer(weather.local_request('珠海今天多少度'),lambda:False,NOW)
        self.assertIn('17.3℃',text)
        self.assertIn('9～20℃',text)
        self.assertIn('101280701',sources[0]['url'])

    def test_reject_mismatched_and_stale(self):
        self.assertFalse(web.forecast(PAGE,'都江堰',NOW,0))
        self.assertFalse(web.forecast(PAGE,'珠海',NOW+dt.timedelta(days=1),0))
        self.assertFalse(web.observation(OBS,'101270111',NOW))
        self.assertFalse(web.observation(OBS,'101280701',NOW+dt.timedelta(hours=2)))
        with patch.object(web,'fetch',side_effect=AssertionError):
            text,_,sources=web.answer(weather.local_request('朝阳区天气'),lambda:False,NOW)
            self.assertIn('北京朝阳',text)
            self.assertIn('长春朝阳',text)
            self.assertFalse(sources)

    def test_switch(self):
        previous=[]
        for q,place in [('今天冷吗都江堰','都江堰'),('珠海今天多少度','珠海'),('明天呢','珠海'),('我这里现在冷吗',None)]:
            self.assertEqual(weather.local_request(q,previous)['city'],place)
            previous.insert(0,dict(role='user',content=q))

    def test_hourly_focus_and_missing_period(self):
        hourly = PAGE.replace('晴','小雨') + (
            '<input id="fc_3h_internal_update_time" value="2026-12-24 07:30"/>'
            'var hour3data={"1d":["24日14时,d07,小雨,14℃","24日20时,n00,晴,8℃",'
            '"24日23时,n01,多云,6℃","25日02时,n07,小雨,3℃"]};')
        with patch.object(web,'fetch',return_value=hourly) as fetch:
            text,_,_=web.answer(weather.local_request('珠海今晚要带伞吗'),lambda:False,NOW)
            fetch.assert_called_once()
            self.assertIn('20 时晴 8℃', text)
            self.assertIn('23 时多云 6℃', text)
            self.assertNotIn('小雨', text)
            self.assertNotIn('记得带伞',text)
        with patch.object(web,'fetch',return_value=PAGE):
            text,_,_=web.answer(weather.local_request('珠海今晚冷吗'),lambda:False,NOW)
            self.assertIn('没有可用的分时数据',text)
            self.assertNotIn('穿厚',text)

    def test_cross_month_and_missing_update_time(self):
        now=dt.datetime(2026,12,31,23,tzinfo=web.CST)
        page=PAGE.replace('2026122408','2026123120')+(
            '<input id="fc_3h_internal_update_time" value="2026-12-31 18:00"/>'
            'var hour3data={"23d":[["01日08时,d00,晴,-4℃","01日14时,d01,多云,3℃"]]}')
        self.assertEqual(web._points(page,'珠海',now,1,'morning'),[(8,-4,'晴')])
        self.assertFalse(web._points(page.replace('2026-12-31','2026-12-29'),'珠海',now,1,'morning'))
        self.assertFalse(web._points(page,'广州',now,1,'morning'))
        midnight=now+dt.timedelta(hours=1,minutes=10)
        obs=OBS.replace('12月24日','12月31日').replace('10:35','23:50')
        self.assertEqual(web.observation(obs,'101280701',midnight),(17.3,'23:50'))

    def test_intent_survives_history_window_and_topic_switch(self):
        import json
        import conversation
        with patch.object(web,'fetch',return_value=PAGE):
            _,_,sources=web.answer(weather.local_request('珠海今晚天气'),lambda:False,NOW)
        rows=[dict(role='assistant',content='旧回答',sources=json.dumps(sources)),dict(role='user',content='冷吗')]
        for q in ('带伞吗','还冷吗','那边呢'):
            intent=weather.local_request(q,rows)
            self.assertEqual((intent['city'],intent['period']),('珠海','evening'))
        intent=weather.local_request('广州明天呢',rows)
        self.assertEqual((intent['city'],intent['day']),('广州',1))
        self.assertIsNone(weather.local_request('我这边呢',rows)['city'])
        for q in ('我在看书呢','午饭呢','身份证号呢','李小红呢'):
            self.assertIsNone(weather.local_request(q,rows),q)
            self.assertEqual(conversation.route(q,True,previous=rows),'local',q)
        for city in ('太原','多伦','冷水江'):
            self.assertEqual(weather.local_request(city+'天气')['city'],city)

    def test_offline_directive_applies_to_both_routes(self):
        import conversation
        for q in ('禁止联网，珠海天气','只在本地查珠海天气','不允许联网查天气','离线查珠海天气',
                  '不要访问网络，附近有什么好吃的','无需联网，珠海未来一周天气','不要查网页，北京最近一周天气'):
            self.assertTrue(weather.no_web(q),q)
            self.assertEqual(conversation.route(q,True),'local',q)
        self.assertFalse(weather.no_web('联网查珠海天气'))
