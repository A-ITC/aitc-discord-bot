"""Tests for lambda/adapters/shared/discord/interaction_type.py."""

from adapters.shared.discord.interaction_type import InteractionType
import unittest


class InteractionTypeTests(unittest.TestCase):
    def test_named_values_match_the_discord_protocol(self):
        for value, name in enumerate(
            (
                "PING",
                "APPLICATION_COMMAND",
                "MESSAGE_COMPONENT",
                "APPLICATION_COMMAND_AUTOCOMPLETE",
                "MODAL_SUBMIT",
            ),
            1,
        ):
            with self.subTest(name=name):
                self.assertIs(InteractionType(value), getattr(InteractionType, name))
                self.assertEqual(InteractionType(value).value, value)
                self.assertIs(
                    InteractionType(InteractionType(value)), InteractionType(value)
                )

    def test_numeric_types_reject_bools_floats_strings_and_unknown_values(self):
        for value in (True, False, 1.0, "1", "", None, [], {}, -1, 0, 99):
            with self.subTest(value=value), self.assertRaises(ValueError):
                InteractionType(value)
