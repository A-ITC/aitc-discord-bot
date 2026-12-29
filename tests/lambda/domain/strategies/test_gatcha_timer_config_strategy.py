"""Tests for lambda/domain/strategies/gatcha_timer_config_strategy.py."""

from unittest.mock import Mock
from domain.errors import InvalidCommand
from domain.strategies.gatcha_timer_config_strategy import GatchaTimerConfigStrategy
from domain.value_objects.command import CommandContext
from domain.services.management_authorization import ADMIN_ROLE_ID
from tests.support.flat_commands import SOURCE, CHANNEL, FlatCommandFixture
from tests.support.dependency_rules import assert_inward_dependencies
import unittest


class FlatCommandTests(FlatCommandFixture):
    def test_strategy_validates_missing_unknown_type_and_range_before_io(self):
        reader, timers = Mock(), Mock()
        strategy = GatchaTimerConfigStrategy(
            timers, reader, SOURCE, frozenset({SOURCE})
        )
        context = CommandContext("job", SOURCE, CHANNEL, 0, 0, 300, (ADMIN_ROLE_ID,))
        valid = {"guild": SOURCE, "channel": CHANNEL, "day": "MON", "hour": 0}
        invalid = [
            dict(valid, hour=True),
            dict(valid, hour="9"),
            dict(valid, hour=24),
            dict(valid, day="secret-day"),
            dict(valid, guild=123),
            dict(valid, extra="secret"),
            {key: value for key, value in valid.items() if key != "channel"},
        ]
        for options in invalid:
            with self.subTest(options=options), self.assertRaises(InvalidCommand):
                strategy.validate(options, context)
        self.assertEqual(
            strategy.validate(valid, context).values["slots"], [{"day": 0, "hour": 0}]
        )
        self.assertEqual(reader.mock_calls, [])
        self.assertEqual(timers.mock_calls, [])


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "domain/strategies/gatcha_timer_config_strategy.py",
            {"botocore", "boto3", "composition", "adapters", "application"},
        )
