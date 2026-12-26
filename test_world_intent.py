import json
import unittest

import weather
import world_cities


class WorldWeatherIntent(unittest.TestCase):
    def test_simple_and_explicit_weather(self):
        cases = [
            ('纽约现在多少度', '纽约', 0, 'now'),
            ('美国纽约市今天天气怎么样', '纽约', 0, 'now'),
            ('联网查一下纽约天气', '纽约', 0, 'now'),
            ('莫斯科明晚冷吗', '莫斯科', 1, 'evening'),
            ('New York 现在冷吗？', '纽约', 0, 'now'),
            ("What's the weather in New York tomorrow morning?", '纽约', 1, 'morning'),
            ('Moscow weather tonight', '莫斯科', 0, 'evening'),
        ]
        for text, city, day, period in cases:
            with self.subTest(text=text):
                request = weather.local_request(text)
                self.assertIsNotNone(request)
                self.assertEqual(world_cities.lookup(request['city'])[0], city)
                self.assertEqual((request['day'],request['period']), (day,period))

    def test_saved_forecast_and_switch(self):
        intent = weather.local_request('纽约明晚冷吗')
        history = [{'role':'assistant','content':'旧预报',
                    'sources':json.dumps([{'_aurora':{'forecast_intent':intent}}])}]
        self.assertEqual(weather.local_request('那里呢',history),intent)
        self.assertEqual(weather.local_request('莫斯科呢',history),dict(intent,city='莫斯科'))
        request = weather.local_request('莫斯科后天呢',history)
        self.assertEqual((request['city'],request['day']), ('莫斯科',2))
        self.assertIsNone(weather.local_request('我这边呢',history)['city'])
        self.assertEqual(weather.local_request('广州呢',history)['city'],'广州')
        self.assertEqual(weather.local_request('带伞吗',history)['city'],'纽约')
        for text in ('我在看书呢','李小红呢','我的密码呢','来个冷笑话','纽约现在几点、天气如何'):
            self.assertIsNone(weather.local_request(text,history),text)

    def test_two_places_and_ordinary_punctuation(self):
        for text in ('纽约和莫斯科现在多少度','纽约、莫斯科天气怎么样','明天纽约与莫斯科天气','纽约莫斯科天气'):
            request = weather.local_request(text)
            self.assertEqual(weather.destinations(request['city']),('纽约','莫斯科'),text)
        self.assertEqual(weather.local_request('纽约，今天多少度')['city'],'纽约')
        self.assertFalse(weather.destinations('纽约和我的地址'))
        self.assertFalse(weather.destinations('纽约和莫斯科和广州'))
        self.assertIsNone(weather.local_request('纽约'))

    def test_existing_offline_and_domestic_policies(self):
        self.assertTrue(weather.no_web('禁止联网查纽约天气'))
        self.assertFalse(weather.explicit_web('不联网查莫斯科天气'))
        self.assertIsNone(weather.local_request('联网查一下广州天气'))
        self.assertEqual(weather.local_request('广州天气')['city'],'广州')
