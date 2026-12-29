"""Tests for lambda/domain/value_objects/member_mapping.py."""

from dataclasses import asdict
import unittest
from domain.value_objects.member_mapping import MemberMapping
from tests.support.member_mappings import DISCORD_ID
from tests.support.dependency_rules import assert_inward_dependencies


class MemberMappingValidationTests(unittest.TestCase):
    """対応表の保存項目と入力制約を確認する。"""

    def test_mapping_keeps_both_ids_as_strings(self) -> None:
        """保存項目を既存の文字列形式で保持する。"""
        mapping = MemberMapping(DISCORD_ID, "alice")
        self.assertEqual(
            asdict(mapping),
            {
                "discord_id": DISCORD_ID,
                "member_id": "alice",
            },
        )

    def test_invalid_ids_are_rejected(self):
        for discord_id in (None, "", "123", 555555555555555555, True):
            with (
                self.subTest(discord_id=discord_id),
                self.assertRaisesRegex(
                    ValueError, "discordId must be a Discord snowflake string"
                ),
            ):
                MemberMapping(discord_id, "alice")
        for member_id in (None, "", " ", "a/b", "a?b", "a#b", "a\\b", "\n", "a" * 129):
            with self.subTest(member_id=member_id), self.assertRaises(ValueError):
                MemberMapping(DISCORD_ID, member_id)


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "domain/value_objects/member_mapping.py",
            {"botocore", "boto3", "composition", "adapters", "application"},
        )
