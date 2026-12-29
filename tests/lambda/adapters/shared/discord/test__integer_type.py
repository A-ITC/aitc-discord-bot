"""Tests for lambda/adapters/shared/discord/_integer_type.py."""

import unittest
from adapters.shared.discord.application_command_type import ApplicationCommandType
from adapters.shared.discord.command_option_type import CommandOptionType
from adapters.shared.discord.component_type import ComponentType
from adapters.shared.discord.interaction_type import InteractionType


class DiscordTypeTests(unittest.TestCase):
    def test_equal_numbers_from_different_type_categories_do_not_compare_equal(self):
        values = (
            InteractionType.PING,
            ApplicationCommandType.CHAT_INPUT,
            CommandOptionType.SUB_COMMAND,
            ComponentType.ACTION_ROW,
        )
        self.assertEqual(len(set(values)), 4)
        for value in values:
            self.assertNotEqual(value, 1)
            self.assertEqual(len({value, type(value)(1)}), 1)
            with self.assertRaises(AttributeError):
                value.value = 99
            for other in values:
                if type(other) is not type(value):
                    with self.assertRaises(ValueError):
                        type(value)(other)
