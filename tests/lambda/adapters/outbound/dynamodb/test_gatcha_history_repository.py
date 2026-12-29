"""Tests for lambda/adapters/outbound/dynamodb/gatcha_history_repository.py."""

from application.mappers.history_identity_mapper import history_identity
from domain.errors import Retryable
from domain.value_objects.history_status import HistoryStatus as Status
from tests.support.gatcha import (
    job as architecture_regressions_job,
    SOURCE,
    DEST,
    history_partition,
    posting_item,
    history_key,
)
from tests.support.architecture_regressions import ArchitectureRegressionFixture
import unittest
from unittest.mock import Mock
from adapters.outbound.dynamodb import GatchaHistoryRepository, GatchaRepositories
from domain.entities.gatcha_history import GatchaHistory
from dataclasses import FrozenInstanceError
from decimal import Decimal
from botocore.exceptions import ClientError
from tests.support.repositories import job as repository_job, RepositoryFixture


class ArchitectureRegressionTests(ArchitectureRegressionFixture):
    def test_illegal_transition_cannot_regress_a_completed_delivery(self):
        value = architecture_regressions_job()
        identity = history_identity(value)
        history = self.repositories.gatcha_history
        history.update(identity, status=Status.SUCCESS)
        execution = self.service.execution_for(identity)
        with self.assertRaises(Retryable):
            execution.retry()
        self.assertIs(history.find_by_job(identity).status, Status.SUCCESS)


class GatchaProtocolTests(unittest.TestCase):
    def test_recent_success_query_pages_past_empty_and_partial_filtered_pages(self):
        table = Mock()
        pk = history_partition(DEST, SOURCE, "MANUAL")
        first_key, second_key = {"PK": pk, "SK": "30"}, {"PK": pk, "SK": "20"}
        successes = [posting_item(str(i)) for i in range(10)]
        table.query.side_effect = [
            {"Items": [], "LastEvaluatedKey": first_key},
            {"Items": successes[:3], "LastEvaluatedKey": second_key},
            {"Items": successes[3:], "LastEvaluatedKey": {"PK": pk, "SK": "10"}},
        ]
        records = GatchaHistoryRepository(table=table).list_recent_successes(
            DEST, SOURCE, "MANUAL"
        )
        self.assertEqual(
            [record.message_id for record in records], [str(i) for i in range(10)]
        )
        self.assertTrue(
            all(
                isinstance(record, GatchaHistory) and record.status is Status.SUCCESS
                for record in records
            )
        )
        calls = [call.kwargs for call in table.query.call_args_list]
        self.assertEqual([call["Limit"] for call in calls], [10, 10, 7])
        self.assertEqual(calls[1]["ExclusiveStartKey"], first_key)
        self.assertEqual(calls[2]["ExclusiveStartKey"], second_key)
        self.assertTrue(
            all(
                call["ConsistentRead"] and not call["ScanIndexForward"]
                for call in calls
            )
        )
        self.assertEqual(
            calls[0]["ExpressionAttributeValues"], {":pk": pk, ":status": "SUCCESS"}
        )
        self.assertEqual(calls[0]["ExpressionAttributeNames"], {"#status": "status"})

    def test_recent_success_query_stops_when_fewer_than_ten_exist(self):
        table = Mock()
        pk = history_partition(DEST, SOURCE, "MANUAL")
        table.query.side_effect = [
            {
                "Items": [posting_item("work")],
                "LastEvaluatedKey": {"PK": pk, "SK": "20"},
            },
            {"Items": []},
        ]
        records = GatchaHistoryRepository(table=table).list_recent_successes(
            DEST, SOURCE, "MANUAL"
        )
        self.assertEqual([record.message_id for record in records], ["work"])
        self.assertEqual(table.query.call_count, 2)

    def test_history_terminal_state_is_an_atomic_update_of_the_same_item(self):
        table = Mock()
        repository = GatchaHistoryRepository(table=table)
        repository.complete_delivery(architecture_regressions_job())
        update = table.update_item.call_args.kwargs
        self.assertEqual(update["Key"], history_key(architecture_regressions_job()))
        self.assertEqual(update["ExpressionAttributeValues"][":done"], "SUCCESS")
        self.assertIn(":delivered", update["ConditionExpression"])
        table.put_item.assert_not_called()


class RepositoryTests(RepositoryFixture):
    def test_history_leases_retry_and_atomic_success_use_the_same_record(self):
        history, request = self.repositories.gatcha_history, repository_job()
        self.assertEqual(history.claim(request, 100).status, Status.RUNNING)
        self.assertIsNone(history.claim(request, 180))
        self.assertEqual(history.claim(request, 181).lease_until, 261)
        history.update(request, status=Status.RETRY, result="temporary_failure")
        self.assertEqual(history.claim(request, 182).result, "temporary_failure")
        with self.assertRaises(ClientError):
            history.complete_delivery(request)
        history.update(
            request,
            status=Status.DELIVERED,
            posted_message_id="posted",
            message_id="message",
        )
        history.complete_delivery(request)
        history.complete_delivery(request)
        self.assertIsNone(history.claim(request, 300))
        saved = history.find_by_job(request)
        self.assertEqual(saved.status, Status.SUCCESS)
        self.assertEqual(saved.posted_message_id, "posted")
        self.assertEqual(saved.timestamp, request["timestamp"])
        self.assertEqual(len(self.table.items), 1)

    def test_gatcha_history_does_not_store_action_or_skipped_for_manual_and_automatic_jobs(
        self,
    ):
        history = self.repositories.gatcha_history
        for request in (repository_job(), repository_job("auto")):
            with self.subTest(action=request["action"]):
                history.claim(request, 100)
                history.update(request, status=Status.DELIVERED, message_id="message")
                history.complete_delivery(request)
                saved = self.table.get_job(request)
                self.assertNotIn("action", saved)
                self.assertNotIn("skipped", saved)
                for name, value in (
                    ("action", request["action"]),
                    ("skipped", ["message"]),
                ):
                    with self.assertRaises(ValueError):
                        history.update(request, **{name: value})


class ReturnsImmutableEntitiesTests(RepositoryFixture):
    def test_returns_immutable_entities(self):
        for value in (self.repositories.gatcha_history.claim(repository_job(), 100),):
            self.assertIsInstance(value, GatchaHistory)
            self.assertNotIsInstance(value, dict)
            with self.assertRaises(FrozenInstanceError):
                value.status = None


class DynamodbDecimalAttributesBecomePythonIntegersTests(RepositoryFixture):
    def test_dynamodb_decimal_attributes_become_python_integers(self):
        history, request = self.repositories.gatcha_history, repository_job()
        history.claim(request, 100)
        saved = self.table.get_job(request)
        self.table.items[saved["PK"], saved["SK"]].update(
            timestamp=Decimal("1000000"),
            leaseUntil=Decimal("180"),
            posted_timestamp_ms=Decimal("1000100"),
        )
        record = history.find_by_job(request)
        self.assertEqual(
            (record.timestamp, record.lease_until, record.posted_timestamp_ms),
            (1000000, 180, 1000100),
        )
        for number in (
            record.timestamp,
            record.lease_until,
            record.posted_timestamp_ms,
        ):
            self.assertIs(type(number), int)


class MalformedItemsRaiseInsteadOfReturningPartialDataTests(RepositoryFixture):
    def test_malformed_items_raise_instead_of_returning_partial_data(self):
        history, request = self.repositories.gatcha_history, repository_job()

        history.claim(request, 100)
        saved = self.table.get_job(request)
        self.table.items[saved["PK"], saved["SK"]]["timestamp"] = Decimal("1.5")
        with self.assertRaises(ValueError):
            history.find_by_job(request)


class MissingItemsAndConflictingClaimsReturnNoneTests(RepositoryFixture):
    def test_missing_items_and_conflicting_claims_return_none(self):
        history, request = self.repositories.gatcha_history, repository_job()

        self.assertIsNone(history.find_by_job(request))
        self.assertIsNotNone(history.claim(request, 100))
        self.assertIsNone(history.claim(request, 100))


class RoundTripsAsAStringAndValueObjectTests(RepositoryFixture):
    def test_history_status_round_trips_as_a_string_and_value_object(self):
        history, request = self.repositories.gatcha_history, repository_job()

        for status in Status:
            with self.subTest(status=status):
                history.update(request, status=status)
                self.assertIs(history.find_by_job(request).status, status)
                self.assertEqual(self.table.get_job(request)["status"], status.value)
                self.assertIs(type(self.table.get_job(request)["status"]), str)

        history.update(request, status=Status.SUCCESS, message_id="message")
        self.assertIs(
            history.list_recent_successes("destination", "source", "MANUAL")[0].status,
            Status.SUCCESS,
        )


class UpdatesRequireAStatusValueObjectBeforeWritingTests(RepositoryFixture):
    def test_updates_require_a_status_value_object_before_writing(self):
        history, request = self.repositories.gatcha_history, repository_job()

        for value in ("SUCCESS", "INVALID", None, 1, {}, []):
            with self.subTest(status=value), self.assertRaises(TypeError):
                history.update(request, status=value)
        self.assertEqual(self.table.items, {})


class UnknownPersistedStatusIsRejectedWhenLoadingTests(RepositoryFixture):
    def test_unknown_persisted_status_is_rejected_when_loading(self):
        history, request = self.repositories.gatcha_history, repository_job()

        history.claim(request, 100)
        saved = self.table.get_job(request)
        self.table.items[saved["PK"], saved["SK"]]["status"] = "INVALID"
        with self.assertRaises(ValueError):
            history.find_by_job(request)


class UpdatesRejectTokensAndChangesToJobIdentityTests(RepositoryFixture):
    def test_updates_reject_tokens_and_changes_to_job_identity(self):
        history, request = self.repositories.gatcha_history, repository_job()

        for name, value in (
            ("token", "private"),
            ("timestamp", 123),
            ("job_id", "other"),
        ):
            with self.subTest(attribute=name), self.assertRaises(ValueError):
                history.update(request, **{name: value})
        self.assertEqual(self.table.items, {})


class UnexpectedDynamodbFailuresAreNotConditionalConflictsTests(RepositoryFixture):
    def test_unexpected_dynamodb_failures_are_not_conditional_conflicts(self):
        for name, method, args, kwargs, operation in (
            ("gatcha_history", "claim", (repository_job(), 100), {}, "update_item"),
        ):
            with self.subTest(method=method):
                table = Mock()
                getattr(table, operation).side_effect = ClientError(
                    {"Error": {"Code": "AccessDeniedException"}}, operation
                )
                repository = getattr(GatchaRepositories(table=table), name)
                with self.assertRaises(ClientError):
                    getattr(repository, method)(*args, **kwargs)
