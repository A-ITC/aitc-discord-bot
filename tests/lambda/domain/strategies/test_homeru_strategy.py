import unittest
from unittest.mock import Mock, patch

from domain.errors import InvalidCommand
from domain.strategies.homeru_strategy import HomeruStrategy


class HomeruStrategyTests(unittest.TestCase):
    def test_no_arguments_roles_or_io_needed(self):
        no_io = Mock(side_effect=AssertionError("Unexpected dependency"))
        strategy = HomeruStrategy()
        arguments = strategy.validate({}, no_io)
        self.assertFalse(strategy.posting)
        with patch(
            "domain.strategies.homeru_strategy.draw", return_value="えらい！"
        ) as draw:
            self.assertEqual(strategy.execute(arguments, no_io, no_io), "えらい！")
        draw.assert_called_once_with()
        no_io.assert_not_called()

    def test_arguments_are_rejected(self):
        with self.assertRaises(InvalidCommand):
            HomeruStrategy().validate({"text": "すごい！"}, Mock())
