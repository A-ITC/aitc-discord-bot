"""Tests for lambda/adapters/shared/discord/component_type.py."""

import unittest
from adapters.shared.discord.component_type import ComponentType


class DiscordTypeTests(unittest.TestCase):
    def test_component_types_match_discord_values_and_reject_unassigned_numbers(self):
        names = (
            "ACTION_ROW",
            "BUTTON",
            "STRING_SELECT",
            "TEXT_INPUT",
            "USER_SELECT",
            "ROLE_SELECT",
            "MENTIONABLE_SELECT",
            "CHANNEL_SELECT",
            "SECTION",
            "TEXT_DISPLAY",
            "THUMBNAIL",
            "MEDIA_GALLERY",
            "FILE",
            "SEPARATOR",
            "CONTAINER",
            "LABEL",
            "FILE_UPLOAD",
            "RADIO_GROUP",
            "CHECKBOX_GROUP",
            "CHECKBOX",
        )
        values = (*range(1, 15), 17, 18, 19, 21, 22, 23)
        for name, value in zip(names, values, strict=True):
            with self.subTest(name=name):
                self.assertIs(ComponentType(value), getattr(ComponentType, name))
        for value in (15, 16, 20):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ComponentType(value)


class ComponentTypeTests(unittest.TestCase):
    def test_numeric_types_reject_bools_floats_strings_and_unknown_values(self):
        for value in (True, False, 1.0, "1", "", None, [], {}, -1, 0, 99):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ComponentType(value)
