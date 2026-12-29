"""Tests for lambda/adapters/shared/discord/application_command_type.py."""

from adapters.shared.discord.application_command_type import ApplicationCommandType
import unittest


class ApplicationCommandTypeTests(unittest.TestCase):
    def test_named_values_match_the_discord_protocol(self):
        for value, name in enumerate(
            ("CHAT_INPUT", "USER", "MESSAGE", "PRIMARY_ENTRY_POINT"), 1
        ):
            with self.subTest(name=name):
                self.assertIs(
                    ApplicationCommandType(value), getattr(ApplicationCommandType, name)
                )
                self.assertEqual(ApplicationCommandType(value).value, value)
                self.assertIs(
                    ApplicationCommandType(ApplicationCommandType(value)),
                    ApplicationCommandType(value),
                )

    def test_numeric_types_reject_bools_floats_strings_and_unknown_values(self):
        for value in (True, False, 1.0, "1", "", None, [], {}, -1, 0, 99):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ApplicationCommandType(value)
