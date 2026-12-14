"""Tests for lambda/domain/value_objects/member_mapping.py."""
from dataclasses import asdict
import unittest
from unittest.mock import Mock
from domain.errors import InvalidCommand
from domain.value_objects.member_mapping import MemberMapping
from ports.identifier_validator import IdentifierValidator
from adapters.inbound.discord.snowflake import SnowflakeValidator
from tests.support.member_mappings import DISCORD_ID
from tests.support.dependency_rules import assert_inward_dependencies


class SnowflakeTests(unittest.TestCase):
    def test_member_mapping_uses_the_port_without_storing_its_implementation(self):
        identifiers = Mock(spec=IdentifierValidator)
        mapping = MemberMapping('555555555555555555', 'alice', identifiers)
        identifiers.validate.assert_called_once_with(mapping.discord_id)
        self.assertEqual(asdict(mapping), {'discord_id': '555555555555555555', 'member_id': 'alice'})
        identifiers.validate.side_effect = InvalidCommand('invalid')
        with self.assertRaisesRegex(ValueError, 'discordId'):
            MemberMapping('invalid', 'alice', identifiers)


class MemberMappingValidationTests(unittest.TestCase):
    def test_invalid_ids_are_rejected(self):
        for discord_id in (None, '', '123', 555555555555555555, True):
            with self.subTest(discord_id=discord_id), self.assertRaises(ValueError):
                MemberMapping(discord_id, 'alice', SnowflakeValidator())
        for member_id in (None, '', ' ', 'a/b', 'a?b', 'a#b', 'a\\b', '\n', 'a' * 129):
            with self.subTest(member_id=member_id), self.assertRaises(ValueError):
                MemberMapping(DISCORD_ID, member_id, SnowflakeValidator())


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(self, 'domain/value_objects/member_mapping.py', {'botocore', 'boto3', 'composition', 'adapters', 'application'})
