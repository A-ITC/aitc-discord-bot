"""Tests for lambda/domain/strategies/gatcha_register_strategy.py."""

from unittest.mock import Mock
from domain.errors import InvalidCommand
from domain.strategies.gatcha_register_strategy import GatchaRegisterStrategy
from domain.value_objects.command import CommandContext
from domain.services.management_authorization import ADMIN_ROLE_ID
from tests.support.flat_commands import SOURCE, CHANNEL, FlatCommandFixture
from tests.support.dependency_rules import assert_inward_dependencies
import unittest


class FlatCommandTests(FlatCommandFixture):
    def test_management_requires_roles_and_message_menu_without_a_trusted_bypass(self):
        reader, sources, works = Mock(), Mock(), Mock()
        strategy = GatchaRegisterStrategy(sources, works, reader, SOURCE)
        options = {"message_id": CHANNEL}
        for roles, menu in [((), True), ((ADMIN_ROLE_ID,), False)]:
            context = CommandContext("job", SOURCE, CHANNEL, 0, 0, 300, roles, menu)
            with (
                self.subTest(roles=roles, menu=menu),
                self.assertRaises(InvalidCommand),
            ):
                strategy.validate(options, context)
        context = CommandContext(
            "job", SOURCE, CHANNEL, 0, 0, 300, (ADMIN_ROLE_ID,), True
        )
        self.assertEqual(strategy.validate(options, context).values, options)
        self.assertEqual(reader.mock_calls + sources.mock_calls + works.mock_calls, [])


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "domain/strategies/gatcha_register_strategy.py",
            {"botocore", "boto3", "composition", "adapters", "application"},
        )
