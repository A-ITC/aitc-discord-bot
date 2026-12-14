"""Portだけを満たす実装への差し替えと、Discord境界の変換を検証する。"""
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lambda"))

from adapters.inbound.discord.command_mapper import map_command
from adapters.inbound.discord.history import history_job, message_identity
from adapters.inbound.discord.interactions import dispatch
from adapters.inbound.http.responses import RequestError
from adapters.inbound.sqs.messages import prepare
from adapters.inbound.sqs.worker_input import worker_input
from adapters.config import Config
from adapters.outbound.discord.errors import DiscordError
from adapters.outbound.discord.gateway import DiscordWorkReader, DiscordWorkPublisher, DiscordInteractionResponder
from application.dto.command_worker_dto import CommandContext
from application.dto.prepared_work import PreparedWork
from application.services.command_planner import CommandPlanner
from application.services.delivery_service import DeliveryService
from application.services.result_notifier import ResultNotifier
from application.services.work_preparer import WorkPreparer
from application.support.time_budget import TimeBudget
from domain.entities.job_history import JobHistory
from domain.entities.source_channel import SourceChannel
from domain.entities.work import Work
from domain.errors import ExternalOperationRejected, RejectionReason, Retryable, TooLarge, UnknownDelivery, WorkUnavailable
from domain.strategies.command_dispatcher import CommandDispatcher
from domain.strategies.ping_strategy import PingStrategy
from domain.value_objects.command import Command
from domain.value_objects.command_action import CommandAction
from domain.value_objects.history_status import HistoryStatus as Status
from domain.value_objects.original_post import OriginalPost
from domain.value_objects.source_info import ChannelInfo, SourceMessage, MemberInfo, PublishedMessage
from ports.delivery import DeliveryHistory, DeliveryLocks
from ports.execution import DeliveryExecution, NotificationExecution
from ports.gatcha import SourceStore, WorkStore, TimerStore, WorkReader, WorkPublisher
from ports.interaction_responder import InteractionResponder
import test_application_usecases as usecase_fixtures
from test_gatcha import APP, AUTHOR, CHANNEL, DEST, NOW, SENT, SOURCE, interaction, job


class DiscordBoundaryTests(unittest.TestCase):
    def test_channel_kinds_are_normalized_before_crossing_the_port(self):
        client = Mock()
        reader = DiscordWorkReader(client)
        for kind, is_text in ((0, True), (5, True), (11, False), (2, False)):
            client.channel.return_value = {"id": CHANNEL, "guild_id": SOURCE, "type": kind, "extra": "ignored"}
            with self.subTest(kind=kind):
                self.assertEqual(reader.channel(CHANNEL), ChannelInfo(CHANNEL, SOURCE, is_text))

    def test_messages_and_members_are_normalized_in_the_adapter(self):
        client = Mock()
        client.message.return_value = {
            "id": "message", "channel_id": CHANNEL, "content": "作品", "attachments": [],
            "timestamp": "2026-01-01T00:00:00Z", "author": {"id": AUTHOR, "username": "author"},
        }
        client.guild_member.return_value = {"nick": "nickname", "roles": ["irrelevant"]}
        reader = DiscordWorkReader(client)
        message = reader.message(CHANNEL, "message")
        self.assertIsInstance(message, SourceMessage)
        self.assertIsInstance(message.post, OriginalPost)
        self.assertTrue(message.has_content)
        self.assertEqual(message.post.posted_at, datetime(2026, 1, 1, tzinfo=timezone.utc))
        self.assertEqual(reader.guild_member(SOURCE, AUTHOR), MemberInfo("nickname"))
        client.message.return_value = {"id": "empty", "channel_id": CHANNEL, "content": "", "attachments": []}
        self.assertEqual(reader.message(CHANNEL, "empty"), SourceMessage("empty", CHANNEL, None))

    def test_only_confirmed_source_message_deletion_allows_permanent_disabling(self):
        for operation in ("channel", "message"):
            for status, code in ((403, 50013), (404, 10003), (404, 10008)):
                client = Mock()
                getattr(client, operation).side_effect = DiscordError(status, code)
                reader = DiscordWorkReader(client)
                args = (CHANNEL,) if operation == "channel" else (CHANNEL, "message")
                with self.subTest(operation=operation, status=status, code=code), self.assertRaises(WorkUnavailable) as caught:
                    getattr(reader, operation)(*args)
                self.assertEqual(caught.exception.deleted, operation == "message" and status == 404 and code == 10008)
                self.assertFalse(hasattr(caught.exception, "status"))
                self.assertFalse(hasattr(caught.exception, "code"))

    def test_optional_member_absence_does_not_hide_authentication_failure(self):
        client = Mock()
        reader = DiscordWorkReader(client)
        for status, code in ((403, 50001), (404, 10007)):
            client.guild_member.side_effect = DiscordError(status, code)
            self.assertIsNone(reader.guild_member(SOURCE, AUTHOR))
        client.guild_member.side_effect = DiscordError(401)
        with self.assertRaises(ExternalOperationRejected) as caught:
            reader.guild_member(SOURCE, AUTHOR)
        self.assertIs(caught.exception.reason, RejectionReason.AUTHENTICATION_FAILED)

    def test_post_and_response_errors_use_the_shared_rejection_contract(self):
        client = Mock()
        publisher, responder = DiscordWorkPublisher(client), DiscordInteractionResponder(client)
        for status, reason in ((400, RejectionReason.INVALID_REQUEST), (401, RejectionReason.AUTHENTICATION_FAILED),
                               (403, RejectionReason.ACCESS_DENIED), (404, RejectionReason.NOT_FOUND),
                               (405, RejectionReason.REJECTED)):
            for operation, invoke in (("post", publisher.post), ("reply", publisher.reply),
                                      ("reply", responder.reply), ("acknowledge", responder.acknowledge)):
                getattr(client, operation).side_effect = DiscordError(status)
                with self.subTest(status=status, operation=operation), self.assertRaises(ExternalOperationRejected) as caught:
                    invoke(job(), {})
                self.assertIs(caught.exception.reason, reason)
                self.assertFalse(hasattr(caught.exception, "status"))
        client.post.side_effect = None
        client.post.return_value = {"id": SENT, "content": "discarded"}
        self.assertEqual(publisher.post(job(), {}), PublishedMessage(SENT))
        client.reply.side_effect = None
        client.reply.return_value = {"id": SENT, "content": "discarded"}
        files = [{"filename": "work.pdf", "data": b"work"}]
        self.assertEqual(publisher.reply(job(), {}, files), PublishedMessage(SENT))
        client.reply.assert_called_with(job(), {}, files)

    def test_uncertain_retryable_and_oversized_results_keep_their_meaning(self):
        client = Mock()
        for error in (Retryable(), UnknownDelivery(), TooLarge()):
            client.post.side_effect = error
            with self.subTest(error=type(error)), self.assertRaises(type(error)) as caught:
                DiscordWorkPublisher(client).post(job(), {})
            self.assertIs(caught.exception, error)


class ConsumerContractTests(unittest.TestCase):
    def test_work_preparation_accepts_only_normalized_source_information(self):
        post = OriginalPost(AUTHOR, "author", None, None, "作品", datetime(2026, 1, 1, tzinfo=timezone.utc), ())
        reader = Mock(spec_set=WorkReader)
        reader.channel.return_value = ChannelInfo(CHANNEL, SOURCE, True)
        reader.message.return_value = SourceMessage("message", CHANNEL, post)
        reader.guild_member.return_value = MemberInfo("nickname")
        reader.attachments.return_value = []
        renderer, lookup = Mock(return_value={"rendered": True}), Mock()
        lookup.resolve.return_value = None
        identifiers = SimpleNamespace(validate=lambda value: value)
        preparer = WorkPreparer(reader, lookup, "https://example.com", renderer=renderer, identifiers=identifiers)
        prepared = preparer.prepare(Work(CHANNEL, "message", True), SOURCE, TimeBudget())
        self.assertEqual(prepared.payload, {"rendered": True})
        self.assertIs(renderer.call_args.args[0], post)
        self.assertEqual(renderer.call_args.kwargs["nickname"], "nickname")

    def delivery(self):
        sources, works, timers = Mock(spec_set=SourceStore), Mock(spec_set=WorkStore), Mock(spec_set=TimerStore)
        history, locks = Mock(spec_set=DeliveryHistory), Mock(spec_set=DeliveryLocks)
        work = Work(CHANNEL, "first", True)
        sources.list_active.return_value = [SourceChannel(CHANNEL, True)]
        sources.find_by_id.return_value = SourceChannel(CHANNEL, True)
        works.list_by_channel.return_value = [work]
        works.find_by_id.return_value = work
        history.list_recent_successes.return_value = []
        preparer = Mock(spec_set=WorkPreparer)
        prepared = PreparedWork(CHANNEL, "first", "source-url", {"rendered": True}, [])
        preparer.prepare.return_value = prepared
        publisher = Mock(spec_set=WorkPublisher)
        publisher.reply.return_value = publisher.post.return_value = PublishedMessage(SENT)
        service = DeliveryService(sources=sources, works=works, timers=timers, history=history, locks=locks,
            preparer=preparer, publisher=publisher, guild_ids={DEST}, clock=lambda: NOW, choose_work=lambda values: values[0])
        return SimpleNamespace(service=service, works=works, locks=locks, preparer=preparer, publisher=publisher, prepared=prepared)

    def test_delivery_uses_only_delivery_state_history_and_lock_contracts(self):
        fixture = self.delivery()
        execution = Mock(spec_set=DeliveryExecution)
        fixture.service.deliver(job(), execution)
        execution.sending.assert_called_once_with(source_channel_id=CHANNEL, message_id="first", source_url="source-url")
        self.assertEqual(execution.delivered.call_args.kwargs["posted_message_id"], SENT)
        fixture.locks.acquire.assert_called_once_with(DEST, SOURCE, "MANUAL", "job1", NOW)
        fixture.locks.release.assert_called_once_with(DEST, SOURCE, "MANUAL", "job1")

    def test_semantic_unavailability_skips_and_disables_only_confirmed_deletions(self):
        for stage in ("prepare", "post"):
            for deleted in (False, True):
                with self.subTest(stage=stage, deleted=deleted):
                    fixture = self.delivery()
                    first, second = Work(CHANNEL, "first", True), Work(CHANNEL, "second", True)
                    fixture.works.list_by_channel.return_value = [first, second]
                    fixture.preparer.prepare.side_effect = lambda work, *_: PreparedWork(
                        work.channel_id, work.message_id, "source-url", {}, [])
                    operation = fixture.preparer.prepare if stage == "prepare" else fixture.publisher.reply
                    operation.side_effect = [WorkUnavailable(deleted=deleted),
                        PreparedWork(CHANNEL, "second", "source-url", {}, []) if stage == "prepare" else PublishedMessage(SENT)]
                    execution = Mock(spec_set=DeliveryExecution)
                    fixture.service.deliver(job(), execution)
                    self.assertEqual(fixture.works.disable.call_count, int(deleted))
                    if deleted:
                        fixture.works.disable.assert_called_once_with(SOURCE, CHANNEL, "first")
                    self.assertEqual(execution.prepare_again.call_count, int(stage == "post"))
                    self.assertEqual(fixture.preparer.prepare.call_args.args[0], second)
                    execution.delivered.assert_called_once()
                    fixture.locks.release.assert_called_once()

    def test_locks_are_released_when_preparation_fails(self):
        fixture = self.delivery()
        fixture.preparer.prepare.side_effect = Retryable()
        with self.assertRaises(Retryable):
            fixture.service.deliver(job(), Mock(spec_set=DeliveryExecution))
        fixture.locks.release.assert_called_once()
        fixture.publisher.post.assert_not_called()
        fixture.publisher.reply.assert_not_called()

    def test_notification_needs_only_its_own_execution_contract(self):
        for expired in (False, True):
            with self.subTest(expired=expired):
                execution = Mock(spec_set=NotificationExecution)
                execution.read.return_value = JobHistory(job_id="job1", timestamp=NOW * 1000,
                    guild_id=DEST, channel_id=CHANNEL, status=Status.NOTIFYING,
                    notification_text="結果", completion_status=Status.SUCCESS)
                responder = Mock(spec_set=InteractionResponder)
                ResultNotifier(responder, clock=lambda: NOW + (891 if expired else 0)).send(job(), execution)
                if expired:
                    execution.abandon_notification.assert_called_once()
                    responder.reply.assert_not_called()
                else:
                    execution.complete_notification.assert_called_once_with(Status.SUCCESS)
                    responder.reply.assert_called_once()

    def test_worker_handles_semantic_errors_without_discord_error_attributes(self):
        for reason in RejectionReason:
            fixture = usecase_fixtures.CommandWorkerUseCaseTests()
            fixture.setUp()
            fixture.operation.side_effect = ExternalOperationRejected(reason)
            with self.subTest(reason=reason), self.assertLogs("application.usecases.command_worker_usecase", "ERROR") as logs:
                fixture.execute()
            self.assertIs(fixture.execution.record.status, Status.FAILED)
            self.assertEqual(logs.records[0].reason, reason.value)
            self.assertIsNotNone(logs.records[0].exc_info)
            self.assertNotIn("discord_status", "\n".join(logs.output))


class CommandBoundaryTests(unittest.TestCase):
    def test_missing_or_non_string_branch_names_are_rejected_as_input_errors(self):
        for option in ({"type": 1}, {"type": 1, "name": 123}):
            incoming = interaction(options=[option])
            dependencies = SimpleNamespace(intake=SimpleNamespace(prepare=prepare))
            with self.subTest(option=option), self.assertRaises(RequestError) as caught:
                dispatch(incoming, Config(APP, b"", frozenset({SOURCE})), dependencies)
            self.assertEqual(caught.exception.status, 400)

    def test_execution_and_audit_use_the_same_path_even_for_invalid_arguments(self):
        leaf = {"type": 1, "name": "config", "options": [{"type": 3, "name": "day", "value": "private-value"}]}
        cases = [
            {"type": 1, "name": "ping"},
            {"type": 1, "name": "gatcha", "options": [{"type": 1, "name": "draw"}]},
            {"type": 1, "name": "gatcha", "options": [{"type": 2, "name": "timer", "options": [leaf]}]},
            {"type": 3, "name": "gatcha register", "target_id": CHANNEL},
            {"type": 3, "name": "gatcha remove"},
            {"type": 2, "name": "future"},
        ]
        for data in cases:
            with self.subTest(data=data):
                incoming = {**interaction(), "data": data}
                message = prepare(incoming, Config(APP, b"", frozenset({SOURCE})), now=NOW)
                request = worker_input(message)
                receipt = history_job(incoming)
                self.assertEqual(receipt["action"], {"command": request.action.command, "sub_command": request.action.sub_command})
                self.assertEqual(message_identity(message).action, request.action)
                if request.command is not None:
                    self.assertEqual(request.command.name, " ".join(filter(None, (request.action.command, request.action.sub_command))))
                self.assertNotIn("private-value", repr(request) + str(receipt))

    def test_planner_uses_normalized_command_and_action_without_reading_raw_data(self):
        wire = {**job(), "data": object(), "roles": []}
        planner = CommandPlanner(lambda _: CommandDispatcher({"ping": PingStrategy()}))
        plan = planner.execute(CommandContext(wire, Command("ping"), CommandAction("ping", "")))
        self.assertEqual(plan.run(None), "Pong!")
        self.assertEqual(plan.job["action"], {"command": "ping", "sub_command": ""})
        self.assertNotIn("data", plan.job)


if __name__ == "__main__":
    unittest.main()
