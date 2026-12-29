"""おみくじの各抽選が互いに独立していることを検証する。"""

import unittest
from unittest.mock import call, patch

from domain.services.omikuji_rules import DETAIL_TEXTS, LUCKY_ITEMS, draw
from domain.value_objects.omikuji import DetailCategory, Fortune, Rating


class OmikujiRulesTests(unittest.TestCase):
    """運勢・アイテム・個別評価の抽選を確認する。"""

    def test_each_detail_draws_a_rating_before_selecting_its_text(self) -> None:
        """運勢にかかわらず項目ごとに三段階評価と文言を選ぶ。"""
        answers = (
            Fortune.GREAT_BLESSING,
            "無",
            Rating.BAD,
            "災いの恐れあり",
            Rating.FAIR,
            "問題なし",
            Rating.GOOD,
            "筆が早く進む進む",
            Rating.BAD,
            "上空に気を付けること",
        )
        with patch(
            "domain.services.omikuji_rules.random.choice", side_effect=answers
        ) as choose:
            result = draw()
        self.assertEqual(len(LUCKY_ITEMS), 18)
        self.assertEqual(result.fortune, Fortune.GREAT_BLESSING)
        self.assertEqual(result.item, "無")
        self.assertEqual(
            [
                (detail.category, detail.rating, detail.text)
                for detail in result.details
            ],
            [
                (DetailCategory.RELATIONSHIPS, Rating.BAD, "災いの恐れあり"),
                (DetailCategory.STUDY, Rating.FAIR, "問題なし"),
                (DetailCategory.CREATIVITY, Rating.GOOD, "筆が早く進む進む"),
                (DetailCategory.HEALTH, Rating.BAD, "上空に気を付けること"),
            ],
        )
        self.assertEqual(
            choose.call_args_list,
            [
                call(tuple(Fortune)),
                call(LUCKY_ITEMS),
                call(tuple(Rating)),
                call(DETAIL_TEXTS[DetailCategory.RELATIONSHIPS][Rating.BAD]),
                call(tuple(Rating)),
                call(DETAIL_TEXTS[DetailCategory.STUDY][Rating.FAIR]),
                call(tuple(Rating)),
                call(DETAIL_TEXTS[DetailCategory.CREATIVITY][Rating.GOOD]),
                call(tuple(Rating)),
                call(DETAIL_TEXTS[DetailCategory.HEALTH][Rating.BAD]),
            ],
        )
