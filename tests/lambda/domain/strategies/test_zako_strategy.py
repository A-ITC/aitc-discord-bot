import unittest
from unittest.mock import Mock, patch

from domain.errors import InvalidCommand
from domain.strategies.zako_strategy import ZakoStrategy
from tests.support.dependency_rules import assert_inward_dependencies


class ZakoStrategyTests(unittest.TestCase):
    def test_no_arguments_roles_or_io_needed(self):
        no_io = Mock(side_effect=AssertionError("Unexpected dependency"))
        strategy = ZakoStrategy()
        arguments = strategy.validate({}, no_io)
        self.assertFalse(strategy.posting)
        with patch(
            "domain.strategies.zako_strategy.draw", return_value="ざぁこ❤️"
        ) as draw:
            self.assertEqual(strategy.execute(arguments, no_io, no_io), "ざぁこ❤️")
        draw.assert_called_once_with()
        no_io.assert_not_called()

    def test_arguments_are_rejected(self):
        with self.assertRaises(InvalidCommand):
            ZakoStrategy().validate({"type": "typeB"}, Mock())

    def test_dependency_direction(self):
        assert_inward_dependencies(
            self,
            "domain/strategies/zako_strategy.py",
            {"adapters", "application", "boto3", "botocore", "composition"},
        )
