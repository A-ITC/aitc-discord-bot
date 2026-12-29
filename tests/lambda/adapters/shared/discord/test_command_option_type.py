"""Tests for lambda/adapters/shared/discord/command_option_type.py."""

from adapters.shared.discord.command_option_type import CommandOptionType
import unittest


class CommandOptionTypeTests(unittest.TestCase):
    def test_named_values_match_the_discord_protocol(self):
        for value, name in enumerate(
            (
                "SUB_COMMAND",
                "SUB_COMMAND_GROUP",
                "STRING",
                "INTEGER",
                "BOOLEAN",
                "USER",
                "CHANNEL",
                "ROLE",
                "MENTIONABLE",
                "NUMBER",
                "ATTACHMENT",
            ),
            1,
        ):
            with self.subTest(name=name):
                self.assertIs(
                    CommandOptionType(value), getattr(CommandOptionType, name)
                )
                self.assertEqual(CommandOptionType(value).value, value)
                self.assertIs(
                    CommandOptionType(CommandOptionType(value)),
                    CommandOptionType(value),
                )

    def test_numeric_types_reject_bools_floats_strings_and_unknown_values(self):
        for value in (True, False, 1.0, "1", "", None, [], {}, -1, 0, 99):
            with self.subTest(value=value), self.assertRaises(ValueError):
                CommandOptionType(value)
