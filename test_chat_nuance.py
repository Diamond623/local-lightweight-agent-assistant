import unittest

import auto_memory
import conversation
import humanities
import weather


class ConversationNuanceTests(unittest.TestCase):
    def test_change_of_subject_after_weather(self):
        previous = [{'role': 'assistant', 'content': weather.CLARIFY, 'sources': '[]'}]
        for question in ('其实我今天挺难过的，只想找个人说说', '先不聊天气了，听我说'):
            self.assertEqual(conversation.route(question, True, previous=previous), 'local')
            self.assertIsNone(weather.request_for(question, previous))
        self.assertEqual(weather.request_for('成都', previous)['city'], '成都')

    def test_rejected_name_cannot_be_saved_by_rule_or_extractor(self):
        question = '别叫我老师，叫我小林。'
        self.assertEqual([row['value'] for row in auto_memory.rules(question)], ['小林'])
        rejected = auto_memory.item('profile.name', '老师', '叫我老师')
        self.assertFalse(auto_memory.valid(question, rejected))

    def test_short_exchange_fits_tight_budget(self):
        turn = [{'role': 'user', 'content': '今天离开了老家'}, {'role': 'assistant', 'content': '我在听'}]
        self.assertEqual(conversation.history(turn[::-1], 240, '突然很想家'), turn)

    def test_book_mention_and_chapter_requests(self):
        self.assertEqual(humanities.excerpt('我妈以前爱读《浮生六记》，今天很想她。'), '')
        self.assertIn('卷二', humanities.excerpt('读读《闲情记趣》'))
        self.assertIn('没有卷五', humanities.excerpt('《浮生六记》卷五写了什么？'))
