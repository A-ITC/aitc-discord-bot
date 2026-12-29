"""Tests for lambda/domain/value_objects/command.py."""

from dataclasses import fields
from domain.value_objects.command import Command, CommandContext
from tests.support.flat_commands import FlatCommandFixture
from tests.support.dependency_rules import assert_inward_dependencies
import unittest


class FlatCommandTests(FlatCommandFixture):
    def test_domain_command_and_context_do_not_contain_wire_or_reply_fields(self):
        self.assertEqual({field.name for field in fields(Command)}, {"name", "options"})
        self.assertFalse(
            {"token", "application_id", "node", "data", "legacy_job", "trusted_legacy"}
            & {field.name for field in fields(CommandContext)}
        )


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "domain/value_objects/command.py",
            {"botocore", "boto3", "composition", "adapters", "application"},
        )
