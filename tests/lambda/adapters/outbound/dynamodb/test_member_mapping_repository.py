"""Tests for lambda/adapters/outbound/dynamodb/member_mapping_repository.py."""

import unittest
from unittest.mock import Mock, patch
from botocore.exceptions import ClientError
from adapters.outbound.dynamodb.member_mapping_repository import MemberMappingRepository
from domain.value_objects.member_mapping import MemberMapping
from tests.support.fake_dynamodb import MemoryTable
from tests.support.member_mappings import DISCORD_ID


class MemberMappingTests(unittest.TestCase):
    def test_valid_mapping_round_trips_and_updates_only_the_same_discord_id(self):
        table = MemoryTable()
        repository = MemberMappingRepository(table=table)
        first = MemberMapping(DISCORD_ID, "alice")
        repository.save(first)
        repository.save(MemberMapping("555555555555555556", "bob"))
        self.assertEqual(repository.find_by_discord_id(DISCORD_ID), first)
        self.assertEqual(repository.resolve(DISCORD_ID), "alice")
        self.assertEqual(
            table.get(f"DISCORD#{DISCORD_ID}", "-"),
            {
                "PK": f"DISCORD#{DISCORD_ID}",
                "SK": "-",
                "discordId": DISCORD_ID,
                "memberId": "alice",
            },
        )
        repository.save(MemberMapping(DISCORD_ID, "new-member"))
        self.assertEqual(repository.resolve(DISCORD_ID), "new-member")
        self.assertEqual(repository.resolve("555555555555555556"), "bob")
        repository.delete(DISCORD_ID)
        repository.delete(DISCORD_ID)
        self.assertIsNone(repository.resolve(DISCORD_ID))

    def test_read_uses_strong_consistency_and_does_not_call_the_web_api(self):
        table = Mock()
        table.get_item.return_value = {
            "Item": {"discordId": DISCORD_ID, "memberId": "alice"}
        }
        with patch(
            "adapters.outbound.discord.transport.request",
            side_effect=AssertionError("Web API call"),
        ):
            self.assertEqual(
                MemberMappingRepository(table=table).resolve(DISCORD_ID), "alice"
            )
        table.get_item.assert_called_once_with(
            Key={"PK": f"DISCORD#{DISCORD_ID}", "SK": "-"}, ConsistentRead=True
        )

    def test_dynamodb_failure_propagates_instead_of_omitting_profile(self):
        table = Mock()
        table.get_item.side_effect = ClientError(
            {"Error": {"Code": "AccessDeniedException"}}, "GetItem"
        )
        with self.assertRaises(ClientError):
            MemberMappingRepository(table=table).resolve(DISCORD_ID)


class MemberMappingStorageValidationTests(unittest.TestCase):
    def test_invalid_stored_data_is_not_treated_as_missing(self):
        table = MemoryTable()
        repository = MemberMappingRepository(table=table)
        for item in (
            {"discordId": DISCORD_ID, "memberId": ""},
            {"memberId": "alice"},
            {"discordId": "555555555555555556", "memberId": "alice"},
        ):
            table.put(f"DISCORD#{DISCORD_ID}", "-", **item)
            with self.subTest(item=item), self.assertRaises(ValueError):
                repository.resolve(DISCORD_ID)
