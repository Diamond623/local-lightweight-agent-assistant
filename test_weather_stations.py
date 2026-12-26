import unittest
from pathlib import Path

from weather_stations import known, lookup


class WeatherStations(unittest.TestCase):
    def test_exact_and_qualified_station(self):
        for place, code in (
            ('四川省成都市郫都区', '101270107'), ('成都郫都', '101270107'),
            ('广东珠海', '101280701'), ('广东省珠海市香洲区', '101280704'),
            ('太原', '101100101'), ('都江堰市', '101270111'),
            ('北京市朝阳区', '101010300'), ('上海浦东', '101020600'),
            ('广西壮族自治区南宁市青秀区', '101300110'), ('承德县', '101090403'),
        ):
            with self.subTest(place=place):
                self.assertEqual([row[0] for row in lookup(place)], [code])

    def test_ambiguous_district_is_not_a_city(self):
        self.assertEqual({row[2] for row in lookup('朝阳区')}, {'北京朝阳', '吉林长春朝阳'})
        self.assertTrue(known('朝阳区'))
        self.assertEqual(lookup('西安'), [('101110101', '西安', '陕西西安')])
        self.assertEqual({row[2] for row in lookup('西安区')}, {'吉林辽源西安', '黑龙江牡丹江西安'})
        for code, name, label in lookup('通州区'):
            self.assertEqual(lookup(label), [(code, name, label)])

    def test_wrong_prefix_and_non_locations(self):
        for text in ('广东省成都市郫都区', '广州香洲区', '江苏珠海', '太原天气', '我在看书', '下周', '', None):
            self.assertFalse(known(text), text)

    def test_catalog_integrity(self):
        codes = set()
        with Path(__file__).with_name('weather_stations.tsv').open(encoding='utf-8') as rows:
            for row in rows:
                province, city, name, code = row.strip().split('\t')
                self.assertRegex(code, r'^101\d{6}$')
                self.assertNotIn(code, codes)
                codes.add(code)
                label = ''.join(dict.fromkeys((province, city, name)))
                self.assertEqual(lookup(label), [(code, name, label)])
        self.assertGreater(len(codes), 3000)
