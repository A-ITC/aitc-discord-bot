"""Protocol identifier boundaries and conversions shared by Discord adapters."""
from dataclasses import asdict
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lambda'))
from adapters.inbound.discord.snowflake import (
    SnowflakeValidator, default_avatar_index, is_snowflake, snowflake, timestamp_ms, validate_discord_id,
)
from domain.errors import InvalidCommand
from domain.value_objects.member_mapping import MemberMapping
from ports.identifier_validator import IdentifierValidator


class SnowflakeTests(unittest.TestCase):
    def test_existing_identifier_length_and_string_contract_is_preserved(self):
        for value in ('1' * 17, '1' * 18, '1' * 19, '1' * 20):
            with self.subTest(value=value):
                self.assertTrue(is_snowflake(value))
                self.assertEqual(snowflake(value), value)
                self.assertEqual(SnowflakeValidator().validate(value), value)
                self.assertEqual(validate_discord_id(value), value)

    def test_invalid_values_are_not_coerced_or_accepted_by_conversions(self):
        invalid = (None, True, 1581098257612800001, 1.0, [], {}, '', '1' * 16, '1' * 21,
                   '1581098257612800001\n', '1581098257612800001/', 'a' * 18, '１' * 18)
        for value in invalid:
            with self.subTest(value=value):
                self.assertFalse(is_snowflake(value))
                for convert in (snowflake, timestamp_ms, default_avatar_index, SnowflakeValidator().validate):
                    with self.subTest(convert=convert), self.assertRaises(InvalidCommand):
                        convert(value)
                with self.assertRaisesRegex(ValueError, 'discordId'):
                    validate_discord_id(value)

    def test_timestamp_and_avatar_index_share_the_discord_timestamp_bits(self):
        self.assertEqual(timestamp_ms('1581098257612800001'), 1797033600000)
        self.assertEqual(timestamp_ms('1581098257616994305'), 1797033600001)
        self.assertEqual(default_avatar_index('1581098257612800001'), 0)
        self.assertEqual(default_avatar_index('1581098257616994305'), 1)

    def test_member_mapping_uses_the_port_without_storing_its_implementation(self):
        identifiers = Mock(spec=IdentifierValidator)
        mapping = MemberMapping('555555555555555555', 'alice', identifiers)
        identifiers.validate.assert_called_once_with(mapping.discord_id)
        self.assertEqual(asdict(mapping), {'discord_id': '555555555555555555', 'member_id': 'alice'})
        identifiers.validate.side_effect = InvalidCommand('invalid')
        with self.assertRaisesRegex(ValueError, 'discordId'):
            MemberMapping('invalid', 'alice', identifiers)


if __name__ == '__main__':
    unittest.main()
