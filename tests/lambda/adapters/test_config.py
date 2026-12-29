"""Tests for lambda/adapters/config.py."""

import unittest
from adapters.config import Config
from tests.support.interactions import GUILD_ID, TEST_ENV


class ConfigurationTests(unittest.TestCase):
    def test_invalid_config_and_deduplication(self):
        config = Config.from_environment(
            TEST_ENV | {"ALLOWED_GUILD_IDS": f"{GUILD_ID},{GUILD_ID}"}
        )
        self.assertEqual(config.guild_ids, frozenset([GUILD_ID]))
        for name, value in (
            ("DISCORD_APPLICATION_ID", "123"),
            ("DISCORD_PUBLIC_KEY", "xx"),
            ("ALLOWED_GUILD_IDS", ""),
            ("ALLOWED_GUILD_IDS", f"{GUILD_ID},"),
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                Config.from_environment(TEST_ENV | {name: value})
