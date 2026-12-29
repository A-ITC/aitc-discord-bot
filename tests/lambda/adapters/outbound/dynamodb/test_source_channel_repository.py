"""Tests for lambda/adapters/outbound/dynamodb/source_channel_repository.py."""

from tests.support.repositories import RepositoryFixture
from dataclasses import FrozenInstanceError
from unittest.mock import Mock
from botocore.exceptions import ClientError
from adapters.outbound.dynamodb import GatchaRepositories
from domain.entities.source_channel import SourceChannel


class RepositoryTests(RepositoryFixture):
    def test_sources_are_scoped_to_guilds_and_reject_older_management_operations(self):
        sources = self.repositories.sources
        self.assertTrue(sources.save("source", "channel", active=True, revision="100"))
        self.assertTrue(sources.save("source", "channel", active=False, revision="102"))
        self.assertFalse(sources.save("source", "channel", active=True, revision="101"))
        sources.save("other-source", "channel", active=True, revision="100")
        self.assertEqual(sources.list_active("source"), [])
        self.assertEqual(sources.list_active("other-source")[0].channel_id, "channel")
        self.assertFalse(sources.find_by_id("source", "channel").active)
        self.assertIsNone(sources.find_by_id("source", "missing"))
        self.assertFalse(hasattr(sources.find_by_id("other-source", "channel"), "PK"))
        self.assertFalse(hasattr(sources.find_by_id("other-source", "channel"), "SK"))


class ReturnsImmutableEntitiesTests(RepositoryFixture):
    def test_returns_immutable_entities(self):
        self.repositories.sources.save("source", "channel", active=True, revision="100")
        for value in (
            self.repositories.sources.find_by_id("source", "channel"),
            self.repositories.sources.list_active("source")[0],
        ):
            self.assertIsInstance(value, SourceChannel)
            self.assertNotIsInstance(value, dict)
            with self.assertRaises(FrozenInstanceError):
                value.active = None


class MalformedItemsRaiseInsteadOfReturningPartialDataTests(RepositoryFixture):
    def test_malformed_items_raise_instead_of_returning_partial_data(self):
        self.table.put("SOURCES|source", "channel", channel_id="channel", active="true")
        with self.assertRaises(ValueError):
            self.repositories.sources.list_active("source")


class MissingItemsReturnNoneTests(RepositoryFixture):
    def test_missing_items_return_none(self):
        self.assertIsNone(self.repositories.sources.find_by_id("source", "missing"))


class UnexpectedDynamodbFailuresAreNotConditionalConflictsTests(RepositoryFixture):
    def test_unexpected_dynamodb_failures_are_not_conditional_conflicts(self):
        for name, method, args, kwargs, operation in (
            (
                "sources",
                "save",
                ("source", "channel"),
                {"active": True, "revision": "100"},
                "put_item",
            ),
        ):
            with self.subTest(method=method):
                table = Mock()
                getattr(table, operation).side_effect = ClientError(
                    {"Error": {"Code": "AccessDeniedException"}}, operation
                )
                repository = getattr(GatchaRepositories(table=table), name)
                with self.assertRaises(ClientError):
                    getattr(repository, method)(*args, **kwargs)
