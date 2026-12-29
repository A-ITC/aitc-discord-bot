"""Tests for lambda/adapters/outbound/dynamodb/slash_commands_history_repository.py."""

from tests.support.worker_helpers import process
from application.mappers.history_identity_mapper import history_identity
from domain.errors import Retryable
from domain.value_objects.history_status import HistoryStatus as Status
from tests.support.gatcha import (
    job as architecture_regressions_job,
    SOURCE,
    NOW,
    DEST,
    CHANNEL,
    history_key,
)
from tests.support.architecture_regressions import ArchitectureRegressionFixture
import unittest
from unittest.mock import Mock
from adapters.outbound.dynamodb import (
    SlashCommandsHistoryRepository,
    GatchaRepositories,
)
from domain.entities.slash_commands_history import SlashCommandsHistory
from tests.support.repositories import job as repository_job, RepositoryFixture
from dataclasses import FrozenInstanceError
from decimal import Decimal
from botocore.exceptions import ClientError
from domain.value_objects.schedule_slot import ScheduleSlot
from domain.value_objects.command_action import CommandAction


class ArchitectureRegressionTests(ArchitectureRegressionFixture):
    def test_intake_failure_cannot_reopen_an_active_management_lease(self):
        value = architecture_regressions_job("channel_add", guild=SOURCE)
        history = self.repositories.slash_commands_history
        identity = history_identity(value)
        history.receive(identity)
        claimed = history.claim(identity, NOW)
        self.assertFalse(
            history.record_intake_failure(identity, retry=True, result="intake_failure")
        )
        self.assertIsNone(history.claim(identity, NOW + 1))
        self.assertEqual(history.find_by_job(identity).lease_until, claimed.lease_until)

    def test_late_intake_error_does_not_reset_pending_result_notification(self):
        value = architecture_regressions_job("channel_add", guild=SOURCE)
        self.discord.reply.side_effect = Retryable("429")
        with self.assertRaises(Retryable):
            process(self.service, value)
        history = self.repositories.slash_commands_history
        self.assertFalse(
            history.record_intake_failure(
                history_identity(value), retry=True, result="intake_failure"
            )
        )
        self.assertIs(history.find_by_job(value).status, Status.NOTIFYING)


class GatchaProtocolTests(unittest.TestCase):
    def test_claim_and_status_updates_use_history_key_and_safe_metadata(self):
        table = Mock()
        repository = SlashCommandsHistoryRepository(table=table)
        request = architecture_regressions_job(
            "timer_config",
            guild=SOURCE,
            args={"guild": DEST, "channel": CHANNEL, "slots": [{"day": 0, "hour": 9}]},
        )
        table.update_item.return_value = {
            "Attributes": {
                "job_id": request["id"],
                "timestamp": request["timestamp"],
                "guild_id": SOURCE,
                "channel_id": CHANNEL,
                "source_guild_id": SOURCE,
                "action": request["action"],
                "status": "RUNNING",
                "leaseUntil": NOW + 80,
                "target_guild_id": DEST,
                "target_channel_id": CHANNEL,
                "target_slots": [{"day": 0, "hour": 9}],
            }
        }
        record = repository.claim(request, NOW)
        self.assertIsInstance(record, SlashCommandsHistory)
        self.assertIs(record.status, Status.RUNNING)
        update = table.update_item.call_args.kwargs
        self.assertEqual(update["Key"], history_key(request))
        fields = {
            update["ExpressionAttributeNames"][name]: update[
                "ExpressionAttributeValues"
            ][value]
            for name, value in (
                assignment.split(" = ")
                for assignment in update["UpdateExpression"][4:].split(", ")
            )
        }
        self.assertEqual(fields["timestamp"], request["timestamp"])
        self.assertEqual(fields["target_guild_id"], DEST)
        self.assertEqual(fields["leaseUntil"], NOW + 80)
        self.assertNotIn("token", fields)
        self.assertNotIn("test-token", str(update))
        repository.update(request, status=Status.EXPIRED)
        self.assertEqual(table.update_item.call_args.kwargs["Key"], update["Key"])


class RepositoryTests(RepositoryFixture):
    def test_slash_command_receipt_and_late_updates_do_not_regress_completed_or_delivered_commands(
        self,
    ):
        history = self.repositories.slash_commands_history
        request = repository_job("register")
        history.receive(request)
        self.assertIs(history.find_by_job(request).status, Status.QUEUED)
        history.claim(request, 100)
        history.update_pending(request, status=Status.DELIVERED)
        history.update_pending(request, status=Status.RETRY)
        self.assertIs(history.find_by_job(request).status, Status.DELIVERED)
        history.update_pending(request, status=Status.SUCCESS)
        history.receive(request)
        history.update_pending(request, status=Status.RETRY)
        self.assertIs(history.find_by_job(request).status, Status.SUCCESS)
        self.assertEqual(len(self.table.items), 1)

    def test_history_actions_must_have_the_command_and_subcommand_string_fields(self):
        for action in (
            "draw",
            {},
            {"command": "gatcha"},
            {"command": "gatcha", "sub_command": None},
            {"command": "gatcha", "sub_command": "draw", "token": "private"},
        ):
            with self.subTest(action=action), self.assertRaises(ValueError):
                self.repositories.slash_commands_history.update(
                    {**repository_job(), "action": action}, status=Status.SUCCESS
                )


class ReturnsImmutableEntitiesTests(RepositoryFixture):
    def test_returns_immutable_entities(self):
        raw_slots = [{"day": 0, "hour": 9}]
        request = repository_job(
            "timer config", args={"guild": "destination", "slots": raw_slots}
        )
        self.repositories.slash_commands_history.receive(request)
        for value in (self.repositories.slash_commands_history.claim(request, 100),):
            self.assertIsInstance(value, SlashCommandsHistory)
            self.assertNotIsInstance(value, dict)
            with self.assertRaises(FrozenInstanceError):
                value.status = None

        self.assertEqual(value.target_slots, (ScheduleSlot(day=0, hour=9),))
        self.assertEqual(value.action, CommandAction("gatcha", "timer config"))
        with self.assertRaises(FrozenInstanceError):
            value.action.command = "ping"
        raw_slots[0]["hour"] = 11
        self.assertEqual(value.target_slots[0].hour, 9)


class MalformedItemsRaiseInsteadOfReturningPartialDataTests(RepositoryFixture):
    def test_malformed_items_raise_instead_of_returning_partial_data(self):
        history, request = (
            self.repositories.slash_commands_history,
            repository_job("register"),
        )

        history.claim(request, 100)
        saved = self.table.get_job(request)
        self.table.items[saved["PK"], saved["SK"]]["timestamp"] = Decimal("1.5")
        with self.assertRaises(ValueError):
            history.find_by_job(request)


class MissingItemsAndConflictingClaimsReturnNoneTests(RepositoryFixture):
    def test_missing_items_and_conflicting_claims_return_none(self):
        history, request = (
            self.repositories.slash_commands_history,
            repository_job("register"),
        )

        self.assertIsNone(history.find_by_job(request))
        self.assertIsNotNone(history.claim(request, 100))
        self.assertIsNone(history.claim(request, 100))


class RoundTripsAsAStringAndValueObjectTests(RepositoryFixture):
    def test_history_status_round_trips_as_a_string_and_value_object(self):
        history, request = (
            self.repositories.slash_commands_history,
            repository_job("register"),
        )

        for status in Status:
            with self.subTest(status=status):
                history.update(request, status=status)
                self.assertIs(history.find_by_job(request).status, status)
                self.assertEqual(self.table.get_job(request)["status"], status.value)
                self.assertIs(type(self.table.get_job(request)["status"]), str)


class UpdatesRequireAStatusValueObjectBeforeWritingTests(RepositoryFixture):
    def test_updates_require_a_status_value_object_before_writing(self):
        history, request = (
            self.repositories.slash_commands_history,
            repository_job("register"),
        )

        for value in ("SUCCESS", "INVALID", None, 1, {}, []):
            with self.subTest(status=value), self.assertRaises(TypeError):
                history.update(request, status=value)
        self.assertEqual(self.table.items, {})


class UnknownPersistedStatusIsRejectedWhenLoadingTests(RepositoryFixture):
    def test_unknown_persisted_status_is_rejected_when_loading(self):
        history, request = (
            self.repositories.slash_commands_history,
            repository_job("register"),
        )

        history.claim(request, 100)
        saved = self.table.get_job(request)
        self.table.items[saved["PK"], saved["SK"]]["status"] = "INVALID"
        with self.assertRaises(ValueError):
            history.find_by_job(request)


class UpdatesRejectTokensAndChangesToJobIdentityTests(RepositoryFixture):
    def test_updates_reject_tokens_and_changes_to_job_identity(self):
        history, request = (
            self.repositories.slash_commands_history,
            repository_job("register"),
        )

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
            (
                "slash_commands_history",
                "claim",
                (repository_job("register"), 100),
                {},
                "update_item",
            ),
            (
                "slash_commands_history",
                "receive",
                (repository_job("register"),),
                {},
                "put_item",
            ),
            (
                "slash_commands_history",
                "update_pending",
                (repository_job("register"),),
                {"status": Status.SUCCESS},
                "update_item",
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
