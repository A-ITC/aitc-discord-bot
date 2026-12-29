"""Tests for lambda/adapters/outbound/dynamodb/delivery_lock_repository.py."""

from domain.errors import Retryable
from tests.support.repositories import RepositoryFixture
from unittest.mock import Mock
from botocore.exceptions import ClientError
from adapters.outbound.dynamodb import GatchaRepositories


class RepositoryTests(RepositoryFixture):
    def test_locks_are_scoped_and_only_the_owner_can_release_them(self):
        locks = self.repositories.delivery_locks
        locks.acquire("destination", "source", "MANUAL", "owner", 100)
        with self.assertRaises(Retryable):
            locks.acquire("destination", "source", "MANUAL", "other", 180)
        locks.release("destination", "source", "MANUAL", "other")
        with self.assertRaises(Retryable):
            locks.acquire("destination", "source", "MANUAL", "other", 100)
        locks.acquire("destination", "other-source", "MANUAL", "other", 100)
        locks.acquire("destination", "source", "AUTO", "other", 100)
        locks.acquire("destination", "source", "MANUAL", "new-owner", 181)
        locks.release("destination", "source", "MANUAL", "owner")
        locks.release("destination", "source", "MANUAL", "new-owner")
        locks.acquire("destination", "source", "MANUAL", "owner", 182)


class UnexpectedDynamodbFailuresAreNotConditionalConflictsTests(RepositoryFixture):
    def test_unexpected_dynamodb_failures_are_not_conditional_conflicts(self):
        for name, method, args, kwargs, operation in (
            (
                "delivery_locks",
                "acquire",
                ("destination", "source", "MANUAL", "job", 100),
                {},
                "put_item",
            ),
            (
                "delivery_locks",
                "release",
                ("destination", "source", "MANUAL", "job"),
                {},
                "delete_item",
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
