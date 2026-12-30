"""Tests for lambda/composition.py."""

from unittest.mock import Mock
from composition import command_dispatcher
from tests.support.gatcha import SOURCE, DEST
from tests.support.command_strategies import CommandStrategyFixture


class CommandStrategyTests(CommandStrategyFixture):
    def test_strategy_selection_is_pure_and_uses_exact_flat_names(self):
        no_io = Mock(side_effect=AssertionError("I/O during selection"))
        tree = command_dispatcher(no_io, no_io, no_io, no_io, {SOURCE, DEST})
        expected = {
            "ping": "PingStrategy",
            "zako": "ZakoStrategy",
            "gatcha draw": "GatchaDrawStrategy",
            "homeru": "HomeruStrategy",
            "omikuji": "OmikujiStrategy",
            "scheduled_post": "ScheduledPostStrategy",
            "gatcha channel add": "GatchaChannelAddStrategy",
            "gatcha channel remove": "GatchaChannelRemoveStrategy",
            "gatcha timer config": "GatchaTimerConfigStrategy",
            "gatcha timer remove": "GatchaTimerRemoveStrategy",
            "gatcha register": "GatchaRegisterStrategy",
            "gatcha remove": "GatchaRemoveStrategy",
        }
        self.assertEqual(set(tree.strategies), set(expected))
        for name, class_name in expected.items():
            self.assertEqual(type(tree.select(name)).__name__, class_name)
        from domain.errors import UnsupportedCommand

        for name in (
            "gatcha",
            "gatcha timer",
            "gatcha draw extra",
            "Gatcha draw",
            "gatcha  draw",
        ):
            with self.subTest(name=name), self.assertRaises(UnsupportedCommand):
                tree.select(name)
        no_io.assert_not_called()
