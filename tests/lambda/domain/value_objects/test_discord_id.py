"""Discord IDの形式と変換値を確認する。"""

import unittest

from domain.errors import InvalidCommand
from domain.value_objects.discord_id import DiscordId


class DiscordIdTests(unittest.TestCase):
    """有効なIDの形式と時刻の復元を検証する。"""

    def test_existing_identifier_length_and_string_contract_is_preserved(self) -> None:
        """17〜20桁の数字列を文字列のまま保持する。"""
        for value in ("1" * 17, "1" * 18, "1" * 19, "1" * 20):
            with self.subTest(value=value):
                self.assertTrue(DiscordId.is_valid(value))
                self.assertEqual(DiscordId(value).value, value)

    def test_invalid_values_are_not_coerced(self) -> None:
        """不正な値をIDに変換できないことを確認する。"""
        invalid = (
            None,
            True,
            1581098257612800001,
            1.0,
            [],
            {},
            "",
            "1" * 16,
            "1" * 21,
            "1581098257612800001\n",
            "1581098257612800001/",
            "a" * 18,
            "１" * 18,
        )
        for value in invalid:
            with self.subTest(value=value):
                self.assertFalse(DiscordId.is_valid(value))
                with self.assertRaises(InvalidCommand):
                    DiscordId(value)

    def test_timestamp_and_avatar_index_share_the_discord_timestamp_bits(self) -> None:
        """時刻部分から生成時刻と既定アバター番号を求める。"""
        first = DiscordId("1581098257612800001")
        second = DiscordId("1581098257616994305")
        self.assertEqual(first.timestamp_ms, 1797033600000)
        self.assertEqual(second.timestamp_ms, 1797033600001)
        self.assertEqual(first.default_avatar_index, 0)
        self.assertEqual(second.default_avatar_index, 1)
