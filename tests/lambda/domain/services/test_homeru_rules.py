import unittest
from unittest.mock import Mock

from domain.services.homeru_rules import TEXTS, draw


class HomeruRulesTests(unittest.TestCase):
    def test_all_thirteen_issue_texts_are_equally_weighted_candidates(self):
        self.assertEqual(
            TEXTS,
            (
                "えらい！",
                "すごい！",
                "神！",
                "素晴らしい！",
                "つよい！",
                "とてもえらい！",
                "最高すぎ",
                "chu!",
                "Beautiful!",
                "Wonderful!",
                "Very fine",
                "ここ10年の最高品質を上回る出来",
                "最高をはるかに超える腕前",
            ),
        )
        for index, text in enumerate(TEXTS):
            with self.subTest(text=text):
                choose = Mock(side_effect=lambda candidates: candidates[index])
                for _ in range(2):
                    self.assertEqual(draw(choose=choose), text)
                self.assertEqual(choose.call_count, 2)
                choose.assert_called_with(TEXTS)
