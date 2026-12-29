"""Tests for lambda/adapters/outbound/dynamodb/work_repository.py."""

import unittest
from unittest.mock import Mock
from adapters.outbound.dynamodb import WorkRepository, GatchaRepositories
from domain.entities.work import Work
from tests.support.gatcha import SOURCE, CHANNEL
from tests.support.repositories import RepositoryFixture
from dataclasses import FrozenInstanceError
from botocore.exceptions import ClientError


class GatchaProtocolTests(unittest.TestCase):
    def test_active_channel_work_queries_keep_prefix_across_pages(self):
        table = Mock()
        pk, prefix = f"WORKS|{SOURCE}", f"{CHANNEL}|"
        key = {"PK": pk, "SK": prefix + "1"}
        work = {**key, "message_id": "1", "channel_id": CHANNEL, "active": True}
        table.query.side_effect = [
            {"Items": [work], "LastEvaluatedKey": key},
            {"Items": []},
        ]
        self.assertEqual(
            WorkRepository(table=table).list_by_channel(SOURCE, CHANNEL),
            [Work(message_id="1", channel_id=CHANNEL, active=True)],
        )
        calls = [call.kwargs for call in table.query.call_args_list]
        self.assertEqual(calls[0]["ExpressionAttributeValues"][":prefix"], prefix)
        self.assertIn("begins_with(SK, :prefix)", calls[0]["KeyConditionExpression"])
        self.assertEqual(calls[1]["ExclusiveStartKey"], key)


class RepositoryTests(RepositoryFixture):
    def test_work_reads_and_disabling_are_scoped_to_the_full_work_identity(self):
        works = self.repositories.works
        for guild, channel in (
            ("source", "channel"),
            ("source", "other-channel"),
            ("other-source", "channel"),
        ):
            works.save(guild, channel, "message", active=True, revision="100")
        works.disable("source", "channel", "message")
        work = works.find_by_id("source", "channel", "message")
        self.assertFalse(work.active)
        self.assertEqual(work.revision, "100".zfill(20))
        self.assertEqual(works.list_by_channel("source", "channel"), [work])
        self.assertTrue(works.find_by_id("source", "other-channel", "message").active)
        self.assertTrue(works.find_by_id("other-source", "channel", "message").active)
        works.disable("source", "channel", "missing")
        self.assertIsNone(works.find_by_id("source", "channel", "missing"))

    def test_work_tombstones_prevent_a_queued_registration_from_reactivating_work(self):
        works = self.repositories.works
        self.assertTrue(
            works.save("source", "channel", "message", active=False, revision="102")
        )
        self.assertFalse(
            works.save("source", "channel", "message", active=True, revision="101")
        )
        self.assertFalse(works.find_by_id("source", "channel", "message").active)
        self.assertTrue(
            works.save("source", "channel", "message", active=True, revision="103")
        )
        self.assertTrue(works.find_by_id("source", "channel", "message").active)


class ReturnsImmutableEntitiesTests(RepositoryFixture):
    def test_returns_immutable_entities(self):
        self.repositories.works.save(
            "source", "channel", "message", active=True, revision="100"
        )
        for value in (
            self.repositories.works.find_by_id("source", "channel", "message"),
            self.repositories.works.list_by_channel("source", "channel")[0],
        ):
            self.assertIsInstance(value, Work)
            self.assertNotIsInstance(value, dict)
            with self.assertRaises(FrozenInstanceError):
                value.active = None


class MalformedItemsRaiseInsteadOfReturningPartialDataTests(RepositoryFixture):
    def test_malformed_items_raise_instead_of_returning_partial_data(self):
        self.table.put(
            "WORKS|source", "channel|message", channel_id="channel", active=True
        )
        with self.assertRaises(ValueError):
            self.repositories.works.find_by_id("source", "channel", "message")


class MissingItemsReturnNoneTests(RepositoryFixture):
    def test_missing_items_return_none(self):
        self.assertIsNone(
            self.repositories.works.find_by_id("source", "channel", "missing")
        )


class UnexpectedDynamodbFailuresAreNotConditionalConflictsTests(RepositoryFixture):
    def test_unexpected_dynamodb_failures_are_not_conditional_conflicts(self):
        for name, method, args, kwargs, operation in (
            ("works", "disable", ("source", "channel", "message"), {}, "update_item"),
        ):
            with self.subTest(method=method):
                table = Mock()
                getattr(table, operation).side_effect = ClientError(
                    {"Error": {"Code": "AccessDeniedException"}}, operation
                )
                repository = getattr(GatchaRepositories(table=table), name)
                with self.assertRaises(ClientError):
                    getattr(repository, method)(*args, **kwargs)
