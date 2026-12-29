import math
import unittest
from unittest.mock import Mock

from domain.services.zako_rules import TYPE_A_TEXTS, TYPE_B_TEXTS, draw
from tests.support.dependency_rules import assert_inward_dependencies


class ZakoRulesTests(unittest.TestCase):
    def test_category_threshold_includes_point_nine(self):
        for value, texts in (
            (0, TYPE_A_TEXTS),
            (0.95, TYPE_A_TEXTS),
            (math.nextafter(0.95, 1), TYPE_B_TEXTS),
            (1, TYPE_B_TEXTS),
        ):
            with self.subTest(value=value):
                random_value = Mock(return_value=value)
                choose = Mock(side_effect=lambda candidates: candidates[-1])
                result = draw(random_value=random_value, choose=choose)
                self.assertEqual(result, texts[-1])
                random_value.assert_called_once_with()
                choose.assert_called_once_with(texts)

    def test_dependency_direction(self):
        assert_inward_dependencies(
            self,
            "domain/services/zako_rules.py",
            {"adapters", "application", "boto3", "botocore", "composition"},
        )
