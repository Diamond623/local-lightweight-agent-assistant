from pathlib import Path
import unittest
from zoneinfo import ZoneInfo

import world_cities as cities


class WorldCities(unittest.TestCase):
    def test_user_examples_and_aliases(self):
        for aliases, expected in [
            (['纽约', '纽约市', '美国纽约', '美国纽约州纽约市', 'New York', 'newyorkcity', 'NYC', 'New York, USA'],
             ('纽约', 40.71, -74.01, 'America/New_York')),
            (['莫斯科', '俄罗斯莫斯科市', 'Moscow','Москва'],
             ('莫斯科', 55.75, 37.62, 'Europe/Moscow')),
        ]:
            for name in aliases:
                with self.subTest(name=name):
                    label, lat, lon, zone = cities.lookup(name)
                    self.assertEqual((label, round(lat, 2), round(lon, 2), zone), expected)

    def test_region_and_ambiguity(self):
        for name in ['成都', '北京', '太原', '朝阳区', '大田', '圣地亚哥', '法国纽约',
                     '俄罗斯纽约', '纽约州', '莫斯科天气', '我在看书', '', None]:
            self.assertFalse(cities.known(name),name)
        self.assertEqual(cities.lookup('美国圣地亚哥')[3], 'America/Los_Angeles')
        self.assertEqual(cities.lookup('智利圣地亚哥')[3], 'America/Santiago')
        self.assertEqual(cities.lookup('加拿大伦敦')[3], 'America/Toronto')
        self.assertEqual(cities.lookup('英国伦敦')[3], 'Europe/London')

    def test_catalog_coordinates_and_timezones(self):
        zones = set()
        rows = Path(cities.__file__).with_suffix('.tsv').read_text(encoding='utf-8').splitlines()
        self.assertGreater(len(rows),10000)
        for row in rows:
            _,lat,lon,zone,_,names = row.split('\t')
            self.assertTrue(-90 <= float(lat) <= 90 and -180 <= float(lon) <= 180)
            self.assertTrue(names and zone)
            zones.add(zone)
        for zone in zones:
            ZoneInfo(zone)
