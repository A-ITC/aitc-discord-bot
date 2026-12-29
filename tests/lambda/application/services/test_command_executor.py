"""Tests for lambda/application/services/command_executor.py."""

from dataclasses import replace
from tempfile import TemporaryDirectory
from functools import partial
from adapters.outbound.discord.presenters.zako_result import prepare_zako_reply
from tests.support.zako import create_images
from application.dto.command_execution_dto import ExecutionPlan, CommandContext
from domain.value_objects.command import Command
from domain.errors import (
    InvalidCommand,
    Retryable,
    UnknownDelivery,
    UnsupportedCommand,
    TooLarge,
    WorkUnavailable,
    ExternalOperationRejected,
    RejectionReason,
)
from domain.value_objects.history_status import HistoryStatus as Status
from tests.support.application_usecases import (
    NOW as application_usecases_NOW,
    GUILD as application_usecases_GUILD,
    CHANNEL as application_usecases_CHANNEL,
    MemoryExecution,
    CommandExecutorFixture,
)
import json
import os
import tests.support.gatcha as fixtures
import tests.support.application_usecases as usecase_fixtures
import unittest
import subprocess
import sys
from unittest.mock import Mock, patch
from tests.support.worker_helpers import process
from application.mappers.history_identity_mapper import history_identity
from adapters.config import Config
from adapters.inbound.discord.interactions import (
    dispatch as architecture_regressions_dispatch,
)
from adapters.inbound.discord.command_input import prepare
from adapters.inbound.sqs.messages import execution_job
from adapters.outbound.discord.gateway import (
    DiscordWorkPublisher,
    DiscordInteractionResponder,
)
from application.support.time_budget import TimeBudget
from adapters.inbound.discord.dependencies import (
    IntakeDependencies,
    InteractionDependencies,
)
from adapters.outbound.discord.errors import DiscordError
from adapters.outbound.discord.transport import Discord
from tests.support.gatcha import (
    add_work,
    interaction as architecture_regressions_interaction,
    job,
    SOURCE,
    DEST,
    APP,
    NOW as architecture_regressions_NOW,
    CHANNEL as gatcha_CHANNEL,
    AUTHOR,
    SENT,
    history_partition,
    posting_item,
    DeliveryFixture as gatcha_DeliveryFixture,
)
from tests.support.architecture_regressions import ArchitectureRegressionFixture
from domain.value_objects.command_action import CommandAction
from tests.support.command_history import (
    dispatch as command_history_dispatch,
    GUILD as command_history_GUILD,
    CHANNEL as command_history_CHANNEL,
    interaction as command_history_interaction,
    CommandHistoryFixture,
)
from composition import interaction_dependencies, build_service as Service
from adapters import aws_runtime as runtime
from domain.services.gatcha_rules import source_url
from domain.services.management_authorization import ADMIN_ROLE_ID
from tests.support.command_strategies import CommandStrategyFixture
from adapters.inbound import command_worker_handler
from adapters.outbound.discord import transport
from tests.support.diagnostics import JOB, sqs_record, RecoveryLoggingFixture
from botocore.exceptions import ClientError
from adapters.outbound.dynamodb.member_mapping_repository import MemberMappingRepository
from domain.value_objects.member_mapping import MemberMapping
from adapters.inbound.discord.history import message_identity, history_job
from tests.support.fake_dynamodb import MemoryTable
from tests.support.gatcha_components_v2 import (
    attachment,
    message,
    decode_request,
    DeliveryFixture as gatcha_components_v2_DeliveryFixture,
)
from tests.support.gatcha_errors import DiscordFailureFixture
from tests.support.port_boundaries import ConsumerContractFixture
from adapters.inbound.sqs.worker_input import worker_input
from tests.support.paths import LAMBDA
from tests.support.dependency_rules import assert_inward_dependencies


class HomeruWorkerTests(CommandStrategyFixture):
    def test_retry_reuses_saved_compliment_and_completed_duplicate_does_not_send(self):
        for index, error in enumerate(
            (Retryable("rate_limit"), UnknownDelivery("response_lost"))
        ):
            with self.subTest(error=type(error).__name__):
                self.discord.reply.reset_mock()
                self.discord.reply.side_effect = [error, {"id": SENT}]
                request = fixtures.interaction(name="homeru", roles=[])
                request["id"] = str(int(request["id"]) + index)
                message = self.message(request)
                with patch(
                    "domain.strategies.homeru_strategy.draw", return_value="えらい！"
                ) as draw:
                    with self.assertRaises(Retryable), self.assertLogs(level="WARNING"):
                        process(self.service, message)
                    record = self.history(request)
                    self.assertIs(record.status, Status.NOTIFYING)
                    self.assertEqual(record.notification_text, "えらい！")
                    self.assertEqual(
                        record.action, CommandAction(command="homeru", sub_command="")
                    )
                    process(self.service, message)
                    process(self.service, message)
                    draw.assert_called_once_with()
                self.assertIs(self.history(request).status, Status.SUCCESS)
                self.assertEqual(self.discord.reply.call_count, 2)
                for call in self.discord.reply.call_args_list:
                    self.assertEqual(
                        call.args[1],
                        {"content": "えらい！", "allowed_mentions": {"parse": []}},
                    )
                    self.assertFalse(call.kwargs.get("files"))
                self.discord.post.assert_not_called()
                self.discord.channel.assert_not_called()
                self.fixture.lookup.resolve.assert_not_called()

    def test_argument_error_is_a_plain_failure_without_drawing(self):
        request = fixtures.interaction(
            name="homeru", options=[{"type": 3, "name": "text", "value": "神！"}]
        )
        with patch("domain.strategies.homeru_strategy.draw") as draw:
            process(self.service, self.message(request))
        self.assertIs(self.history(request).status, Status.FAILED)
        draw.assert_not_called()
        self.assertIn("引数が不正", self.discord.reply.call_args.args[1]["content"])


class ZakoWorkerTests(CommandStrategyFixture):
    def setUp(self):
        super().setUp()
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.images = create_images(self.temp.name)
        self.choose_image = Mock(side_effect=lambda images: images[0])
        self.service.notifier.renderers["zako"] = partial(
            prepare_zako_reply, image_root=self.images, choose_image=self.choose_image
        )
        draw = patch("domain.strategies.zako_strategy.draw", return_value="創作して❤️")
        self.draw = draw.start()
        self.addCleanup(draw.stop)

    def test_retry_reuses_saved_text_but_reselects_image_without_storing_it(self):
        for index, error in enumerate(
            (Retryable("rate_limit"), UnknownDelivery("response_lost"))
        ):
            with self.subTest(error=type(error).__name__):
                self.draw.reset_mock()
                self.choose_image.reset_mock()
                self.choose_image.side_effect = lambda images: images[
                    self.choose_image.call_count - 1
                ]
                (self.images / "typeA" / "second.png").write_bytes(b"second image")
                self.discord.reply.reset_mock()
                self.discord.reply.side_effect = [error, {"id": SENT}]
                request = fixtures.interaction(name="zako", roles=[])
                request["id"] = str(int(request["id"]) + index)
                message = self.message(request)
                with self.assertRaises(Retryable), self.assertLogs(level="WARNING"):
                    process(self.service, message)
                record = self.history(request)
                self.assertIs(record.status, Status.NOTIFYING)
                self.assertEqual(record.notification_text, "創作して❤️")
                process(self.service, message)
                process(
                    self.service, message
                )  # Completed duplicate must not draw or send again.
                self.assertIs(self.history(request).status, Status.SUCCESS)
                texts = [
                    call.args[1]["components"][0]["components"][0]["components"][0][
                        "content"
                    ]
                    for call in self.discord.reply.call_args_list
                ]
                self.assertEqual(texts, ["創作して❤️", "創作して❤️"])
                self.draw.assert_called_once_with()
                self.assertEqual(self.choose_image.call_count, 2)
                images = [
                    call.kwargs["files"][0]["data"]
                    for call in self.discord.reply.call_args_list
                ]
                self.assertNotEqual(images[0], images[1])
                stored = json.dumps(
                    list(self.fixture.store.items.values()), ensure_ascii=False
                )
                for value in (
                    "first.png",
                    "second.png",
                    "thumbnail.png",
                    "notification_kind",
                    "test-token",
                ):
                    self.assertNotIn(value, stored)
                self.discord.post.assert_not_called()
                self.discord.channel.assert_not_called()
                self.fixture.lookup.resolve.assert_not_called()

    def test_storage_failure_after_send_reuses_saved_text_on_retry(self):
        history = self.repositories.slash_commands_history
        original = history.transition

        def transition(identity, **values):
            if values["status"] is Status.SUCCESS:
                raise RuntimeError("storage unavailable after reply")
            return original(identity, **values)

        request = fixtures.interaction(name="zako", roles=[])
        message = self.message(request)
        with (
            patch.object(history, "transition", side_effect=transition),
            self.assertRaises(RuntimeError),
        ):
            process(self.service, message)
        self.assertIs(self.history(request).status, Status.NOTIFYING)
        process(self.service, message)
        self.draw.assert_called_once_with()
        self.assertEqual(self.history(request).notification_text, "創作して❤️")
        self.assertEqual(self.choose_image.call_count, 2)
        self.assertIs(self.history(request).status, Status.SUCCESS)

    def test_expired_notification_does_not_select_an_image_or_send_again(self):
        self.discord.reply.side_effect = Retryable("rate_limit")
        request = fixtures.interaction(name="zako", roles=[])
        message = self.message(request)
        with self.assertRaises(Retryable), self.assertLogs(level="WARNING"):
            process(self.service, message)
        self.service.notifier.clock = lambda: architecture_regressions_NOW + 891
        with self.assertLogs(level="WARNING"):
            process(self.service, message)
        self.draw.assert_called_once_with()
        self.assertEqual(self.choose_image.call_count, 1)
        self.assertEqual(self.discord.reply.call_count, 1)
        self.assertIs(self.history(request).status, Status.SUCCESS)
        self.assertEqual(self.history(request).result, "notification_expired")

    def test_argument_error_is_a_plain_failure_without_drawing(self):
        request = fixtures.interaction(
            name="zako", options=[{"type": 3, "name": "type", "value": "typeB"}]
        )
        process(self.service, self.message(request))
        self.assertIs(self.history(request).status, Status.FAILED)
        self.draw.assert_not_called()
        self.choose_image.assert_not_called()
        self.assertIn("content", self.discord.reply.call_args.args[1])


class CommandExecutorTests(CommandExecutorFixture):
    def test_claims_before_running_and_notifies_using_the_same_execution(self):
        output = self.execute()
        self.assertEqual(output.job_id, self.job["id"])
        self.assertEqual(self.events, ["claim", "operation", "notify"])
        self.assertIs(self.execution.record.status, Status.SUCCESS)
        self.assertEqual(self.execution.record.notification_text, "Pong!")
        self.operation.assert_called_once_with(self.execution)
        context = self.dispatcher.execute.call_args.args[0]
        self.assertEqual(context.message, self.message)
        self.assertNotIn("private-token", repr(context))

    def test_completed_duplicate_does_not_repeat_operation_or_notification(self):
        self.execute()
        self.execute()
        self.operation.assert_called_once()
        self.notifier.send.assert_called_once()
        self.assertEqual(self.events.count("claim"), 1)

    def test_notification_retry_does_not_reapply_business_operation(self):
        self.notifier.send.side_effect = Retryable("reply temporarily unavailable")
        with self.assertRaises(Retryable):
            self.execute()
        self.assertIs(self.execution.record.status, Status.NOTIFYING)
        self.notifier.send.side_effect = self.notify
        self.execute()
        self.operation.assert_called_once()
        self.assertEqual(self.notifier.send.call_count, 2)
        self.assertEqual(self.events.count("claim"), 1)
        self.assertIs(self.execution.record.status, Status.SUCCESS)

    def test_validation_and_unsupported_commands_record_failure_without_running(self):
        for error, result in (
            (InvalidCommand("引数が不正です。"), "invalid_command"),
            (UnsupportedCommand("利用できません。"), "unsupported_command"),
        ):
            with self.subTest(result=result):
                self.setUp()
                self.dispatcher.execute.side_effect = error
                self.execute()
                self.assertIs(self.execution.record.status, Status.FAILED)
                self.assertEqual(self.execution.record.result, result)
                self.operation.assert_not_called()
                self.history.update_pending.assert_not_called()

    def test_expired_command_notifies_without_running(self):
        self.usecase.clock = lambda: application_usecases_NOW + 301
        self.execute()
        self.operation.assert_not_called()
        self.assertIs(self.execution.record.status, Status.EXPIRED)
        self.assertEqual(self.execution.record.result, "deadline_exceeded")

    def test_busy_job_is_left_for_retry(self):
        self.execution.busy = True
        with self.assertRaises(Retryable):
            self.execute()
        self.operation.assert_not_called()
        self.notifier.send.assert_not_called()

    def test_transient_operation_failure_marks_retry_and_propagates(self):
        self.operation.side_effect = Retryable("retry")
        with self.assertRaises(Retryable):
            self.execute()
        self.assertIs(self.execution.record.status, Status.RETRY)

    def test_unknown_public_send_is_not_retried(self):
        def unknown(_):
            self.execution.record = replace(
                self.execution.record, status=Status.SENDING
            )
            raise UnknownDelivery("response lost")

        self.operation.side_effect = unknown
        self.dispatcher.execute.return_value = ExecutionPlan(
            self.job, self.operation, posting=True
        )
        with self.assertLogs("application.services.command_executor", "ERROR"):
            self.execute()
        self.assertIs(self.execution.record.status, Status.UNKNOWN)
        self.notifier.send.assert_not_called()
        self.execute()
        self.operation.assert_called_once()

    def test_interrupted_send_is_not_reexecuted_after_lease_expiry(self):
        self.execution.record = replace(
            self.execution.record,
            status=Status.SENDING,
            lease_until=application_usecases_NOW - 1,
        )
        self.execute()
        self.assertIs(self.execution.record.status, Status.UNKNOWN)
        self.operation.assert_not_called()

    def test_manual_delivery_completes_without_link_notification_and_updates_command_history(
        self,
    ):
        self.job.update(
            action={"command": "gatcha", "sub_command": "draw"},
            source_guild_id=application_usecases_GUILD,
        )
        self.execution = MemoryExecution(self.job)
        self.execution_for.return_value = self.execution

        def delivered(_):
            self.execution.record = replace(
                self.execution.record,
                status=Status.DELIVERED,
                posted_message_id="666666666666666666",
            )

        self.operation.side_effect = delivered
        self.dispatcher.execute.return_value = ExecutionPlan(
            self.job, self.operation, posting=True
        )
        self.execute()
        self.assertIs(self.execution.record.status, Status.SUCCESS)
        self.assertIsNone(self.execution.record.notification_text)
        self.notifier.send.assert_not_called()
        self.history.update_pending.assert_called_once()
        self.assertTrue(self.history.update_pending.call_args.kwargs["after_delivery"])

    def test_group_command_uses_only_the_current_message_and_flat_command(self):
        self.message["data"] = {"type": 1, "name": "gatcha channel add", "options": {}}
        self.execute()
        context = self.dispatcher.execute.call_args.args[0]
        self.assertFalse(hasattr(context, "legacy_job"))
        self.assertEqual(context.command, Command("gatcha channel add", {}))

    def test_scheduled_job_uses_delivery_without_dispatch_or_private_notification(self):
        job = {
            "kind": "scheduled",
            "id": "scheduled",
            "timestamp": application_usecases_NOW * 1000,
            "created_at": application_usecases_NOW,
            "deadline": application_usecases_NOW + 300,
            "guild_id": application_usecases_GUILD,
            "channel_id": application_usecases_CHANNEL,
            "source_guild_id": application_usecases_GUILD,
            "action": {"command": "gatcha", "sub_command": "auto"},
            "timer_version": "v1",
        }
        self.execution = MemoryExecution(job)
        self.execution_for.return_value = self.execution

        def delivered(*_):
            self.execution.record = replace(
                self.execution.record, status=Status.DELIVERED
            )

        self.delivery.deliver.side_effect = delivered
        self.execute(job)
        self.delivery.deliver.assert_called_once_with(job, self.execution)
        self.dispatcher.execute.assert_not_called()
        self.notifier.send.assert_not_called()
        self.assertIs(self.execution.record.status, Status.SUCCESS)


class ArchitectureRegressionTests(ArchitectureRegressionFixture):
    def test_failed_operation_retries_only_its_error_notification(self):
        value = job("channel_add", guild=SOURCE)
        self.discord.channel.side_effect = DiscordError(403)
        self.discord.reply.side_effect = Retryable("429")
        with self.assertRaises(Retryable):
            process(self.service, value)
        history = self.repositories.slash_commands_history
        pending = history.find_by_job(value)
        self.assertIs(pending.status, Status.NOTIFYING)
        self.assertIs(pending.completion_status, Status.FAILED)
        self.discord.reply.side_effect = None
        process(self.service, value)
        self.discord.channel.assert_called_once()
        self.assertEqual(self.discord.reply.call_count, 2)
        self.assertIs(history.find_by_job(value).status, Status.FAILED)

    def test_successful_management_is_not_reapplied_when_reply_result_is_unknown(self):
        value = job("channel_add", guild=SOURCE)
        self.discord.reply.side_effect = UnknownDelivery("timeout")
        with patch.object(
            self.repositories.sources, "save", wraps=self.repositories.sources.save
        ) as save:
            with self.assertRaises(Retryable):
                process(self.service, value)
            self.assertTrue(
                self.repositories.sources.find_by_id(SOURCE, value["channel_id"]).active
            )
            self.discord.reply.side_effect = None
            process(self.service, value)
            save.assert_called_once()
        history = self.repositories.slash_commands_history.find_by_job(value)
        self.assertIs(history.status, Status.SUCCESS)
        self.assertNotIn(value["token"], str(self.fixture.store.items))

    def test_direct_execution_edits_original_reply_without_public_post(self):
        add_work(self.fixture.store)
        incoming = architecture_regressions_interaction(
            options=[{"type": 1, "name": "draw"}]
        )
        value = prepare(
            incoming,
            Config(APP, b"0" * 32, frozenset({SOURCE, DEST})),
            now=architecture_regressions_NOW,
        )
        client, queue = Discord("bot-token"), Mock()
        queue.enqueue.side_effect = Retryable("accepted_but_response_lost")
        dependencies = InteractionDependencies(
            IntakeDependencies(
                lambda *_: value,
                lambda: self.repositories.slash_commands_history,
                lambda: self.service,
                client,
            )
        )
        requests = []

        def network(host, method, path, headers, body, **kwargs):
            data = json.loads(body) if body else {}
            requests.append((method, path, headers, data))
            return (
                (204, b"")
                if path.endswith("/callback")
                else (200, b'{"id":"666666666666666666"}')
            )

        self.service.delivery.publisher = DiscordWorkPublisher(client)
        self.service.notifier.responder = DiscordInteractionResponder(client)
        with patch("adapters.outbound.discord.transport.request", side_effect=network):
            self.assertIsNone(
                architecture_regressions_dispatch(
                    incoming, Config(APP, b"0" * 32, frozenset({SOURCE})), dependencies
                )
            )
            process(self.service, value)
        self.assertEqual(requests[0][3], {"type": 5})
        public = [r for r in requests if r[0] == "POST" and "/channels/" in r[1]]
        self.assertEqual(public, [])
        self.assertEqual(requests[-1][0], "PATCH")
        self.assertTrue(requests[-1][1].endswith("/messages/@original"))
        self.assertEqual(requests[-1][3]["flags"], 32768)
        self.assertIn("components", requests[-1][3])
        self.assertIsNone(requests[-1][3]["content"])
        self.assertEqual(requests[-1][3]["embeds"], [])
        self.assertIsNone(requests[-1][3]["poll"])
        self.assertNotIn("Authorization", requests[-1][2])
        self.assertEqual(
            self.repositories.slash_commands_history.find_by_job(
                history_identity(
                    {**value, "action": {"command": "gatcha", "sub_command": "draw"}}
                )
            ).result,
            "completed",
        )
        self.assertIs(
            self.repositories.gatcha_history.find_by_job(
                {
                    **value,
                    "action": {"command": "gatcha", "sub_command": "draw"},
                    "source_guild_id": SOURCE,
                }
            ).status,
            Status.SUCCESS,
        )

    def test_preparation_exceeding_budget_does_not_start_a_send(self):
        add_work(self.fixture.store)
        elapsed = [0.0]
        self.service.delivery.budget_factory = lambda: TimeBudget(
            clock=lambda: elapsed[0]
        )

        def slow_lookup(*args):
            elapsed[0] = 36
            return None

        self.fixture.lookup.resolve.side_effect = slow_lookup
        with self.assertRaises(Retryable):
            process(self.service, job())
        self.discord.reply.assert_not_called()
        self.assertIs(
            self.repositories.gatcha_history.find_by_job(job()).status, Status.RETRY
        )

    def test_catalogue_reads_are_part_of_preparation_budget(self):
        add_work(self.fixture.store)
        elapsed = [0.0]
        self.service.delivery.budget_factory = lambda: TimeBudget(
            clock=lambda: elapsed[0]
        )
        original = self.repositories.sources.list_active

        def slow_catalogue(guild):
            result = original(guild)
            elapsed[0] = 36
            return result

        with patch.object(
            self.repositories.sources, "list_active", side_effect=slow_catalogue
        ):
            with self.assertRaises(Retryable):
                process(self.service, job())
        self.discord.message.assert_not_called()
        self.discord.reply.assert_not_called()


class CommandHistoryTests(CommandHistoryFixture):
    def test_ping_has_one_command_history_with_empty_subcommand_and_no_tokens(self):
        request = command_history_interaction()
        for _ in range(2):
            self.assertIsNone(command_history_dispatch(request, self.config))
            self.assertEqual(self.callback.call_args.args[1], {"type": 5})
            process(self.service, self.queued_job())
        self.assertEqual(self.discord.reply.call_args.args[1]["content"], "Pong!")
        self.discord.reply.assert_called_once()
        self.assertEqual(len(self.table.items), 1)
        record = self.record(request)
        self.assertEqual(record.action, CommandAction(command="ping", sub_command=""))
        self.assertIs(record.status, Status.SUCCESS)
        self.assertIsNone(record.source_guild_id)
        self.assertNotIn("private-token", str(self.table.items))
        self.queue.send_message.assert_not_called()

    def test_unknown_command_records_only_command_path_without_arbitrary_options(self):
        request = command_history_interaction(
            "future",
            [
                {
                    "type": 2,
                    "name": "group",
                    "options": [
                        {
                            "type": 1,
                            "name": "run",
                            "options": [
                                {"type": 3, "name": "secret", "value": "private-option"}
                            ],
                        }
                    ],
                }
            ],
        )
        command_history_dispatch(request, self.config)
        process(self.service, self.queued_job())
        record = self.record(request)
        self.assertEqual(
            record.action, CommandAction(command="future", sub_command="group run")
        )
        self.assertIs(record.status, Status.FAILED)
        self.assertEqual(record.result, "unsupported_command")
        self.assertNotIn("private-option", str(self.table.items))

    def test_invalid_ping_options_are_recorded_as_failed(self):
        request = command_history_interaction(
            options=[{"type": 3, "name": "extra", "value": "private-option"}]
        )
        command_history_dispatch(request, self.config)
        process(self.service, self.queued_job())
        self.assertEqual(self.record(request).result, "invalid_command")
        self.assertIs(self.record(request).status, Status.FAILED)

    def test_rejected_management_command_uses_common_execution_failure(self):
        request = command_history_interaction(
            "gatcha",
            [{"type": 2, "name": "channel", "options": [{"type": 1, "name": "add"}]}],
        )
        request["member"]["roles"] = []
        self.assertIsNone(command_history_dispatch(request, self.config))
        self.assertEqual(self.callback.call_args.args[1]["type"], 5)
        self.assertIs(self.record(request).status, Status.QUEUED)
        process(self.service, self.queued_job())
        record = self.record(request)
        self.assertEqual(
            record.action, CommandAction(command="gatcha", sub_command="channel add")
        )
        self.assertIs(record.status, Status.FAILED)
        self.queue.send_message.assert_not_called()
        self.discord.channel.assert_not_called()

    def test_management_receipt_can_be_claimed_immediately_and_repeated_intake_preserves_success(
        self,
    ):
        request = command_history_interaction(
            "gatcha",
            [{"type": 2, "name": "channel", "options": [{"type": 1, "name": "add"}]}],
        )
        command_history_dispatch(request, self.config)
        self.assertIs(self.record(request).status, Status.QUEUED)
        job = self.queued_job()
        process(self.service, job)
        self.assertIs(self.record(request).status, Status.SUCCESS)
        command_history_dispatch(request, self.config)
        self.assertIs(self.record(request).status, Status.SUCCESS)
        process(self.service, self.queued_job())
        self.discord.reply.assert_called_once()
        self.assertEqual(
            len(self.table.items), 2
        )  # source channel plus command history

    def test_context_menu_registration_is_recorded_as_a_gatcha_command(self):
        request = command_history_interaction()
        request["data"] = {
            "type": 3,
            "name": "gatcha register",
            "target_id": "444444444444444444",
        }
        self.table.put(
            f"SOURCES|{command_history_GUILD}",
            command_history_CHANNEL,
            channel_id=command_history_CHANNEL,
            active=True,
        )
        command_history_dispatch(request, self.config)
        process(self.service, self.queued_job())
        record = self.record(request)
        self.assertEqual(
            record.action, CommandAction(command="gatcha", sub_command="register")
        )
        self.assertEqual(record.target_message_id, "444444444444444444")
        self.assertIs(record.status, Status.SUCCESS)
        self.assertFalse(
            any(pk.startswith("GATCHA_HISTORY|") for pk, _ in self.table.items)
        )

    def test_manual_draw_keeps_separate_command_and_posting_records(self):
        request, job = self.draw()
        self.assertIs(self.record(request).status, Status.QUEUED)
        self.assertIsNone(
            self.repositories.gatcha_history.find_by_job(
                {**execution_job(job), "source_guild_id": command_history_GUILD}
            )
        )
        process(self.service, job)
        posted = self.repositories.gatcha_history.find_by_job(
            {**execution_job(job), "source_guild_id": command_history_GUILD}
        )
        command = self.record(request)
        self.assertIs(command.status, Status.SUCCESS)
        self.assertIs(posted.status, Status.SUCCESS)
        self.assertEqual(posted.posted_message_id, "666666666666666666")
        self.assertFalse(hasattr(posted, "action"))
        self.assertFalse(hasattr(posted, "skipped"))
        self.assertFalse(hasattr(command, "posted_message_id"))
        self.assertEqual(
            command.action, CommandAction(command="gatcha", sub_command="draw")
        )
        self.assertEqual(
            len(
                self.repositories.gatcha_history.list_recent_successes(
                    command_history_GUILD, command_history_GUILD, "MANUAL"
                )
            ),
            1,
        )

    def test_command_history_failure_after_post_is_recovered_without_posting_again(
        self,
    ):
        request, job = self.draw()
        with patch.object(
            self.repositories.slash_commands_history,
            "update_pending",
            side_effect=Retryable(),
        ):
            with self.assertRaises(Retryable):
                process(self.service, job)
        self.assertIs(self.record(request).status, Status.QUEUED)
        process(self.service, job)
        self.assertIs(self.record(request).status, Status.SUCCESS)
        self.discord.reply.assert_called_once()

    def test_unavailable_queue_does_not_affect_common_execution(self):
        request, job = self.draw()
        self.queue.send_message.side_effect = RuntimeError("private-transport-error")
        self.assertIsNone(command_history_dispatch(request, self.config))
        self.error_reply.assert_not_called()
        self.assertIs(self.record(request).status, Status.QUEUED)
        process(self.service, job)
        self.assertIs(self.record(request).status, Status.SUCCESS)
        self.assertEqual(self.record(request).result, "completed")
        self.assertNotIn("private-transport-error", str(self.table.items))

    def test_automatic_post_has_no_slash_command_history(self):
        _, job = self.draw()
        self.table.items = {
            key: item
            for key, item in self.table.items.items()
            if not key[0].startswith("SLASH_COMMANDS_HISTORY|")
        }
        automatic = {
            **execution_job(job),
            "id": "auto-job",
            "action": {"command": "gatcha", "sub_command": "auto"},
            "source_guild_id": command_history_GUILD,
            "timer_version": "v1",
        }
        for name in ("data", "roles", "args"):
            automatic.pop(name, None)
        automatic.update(kind="scheduled", deadline=automatic["created_at"] + 300)
        automatic.pop("token")
        automatic.pop("application_id")
        self.repositories.timers.save(
            command_history_GUILD,
            channel_id=command_history_CHANNEL,
            source_guild_id=command_history_GUILD,
            slots=[{"day": 0, "hour": 9}],
            revision="v1",
        )
        self.discord.post.return_value = {"id": "666666666666666666"}
        process(self.service, automatic)
        self.assertIs(
            self.repositories.gatcha_history.find_by_job(automatic).status,
            Status.SUCCESS,
        )
        self.assertFalse(
            any(pk.startswith("SLASH_COMMANDS_HISTORY|") for pk, _ in self.table.items)
        )


class CommandStrategyTests(CommandStrategyFixture):
    def test_one_flat_json_message_per_command_runs_through_execution(self):
        requests = [
            architecture_regressions_interaction(name="ping"),
            architecture_regressions_interaction(options=[{"type": 1, "name": "draw"}]),
            architecture_regressions_interaction(
                options=[
                    {
                        "type": 2,
                        "name": "channel",
                        "options": [{"type": 1, "name": "add"}],
                    }
                ],
                roles=[ADMIN_ROLE_ID],
            ),
            fixtures.CommandFixture().timer_request(),
            {
                **architecture_regressions_interaction(roles=[ADMIN_ROLE_ID]),
                "data": {
                    "type": 3,
                    "name": "gatcha register",
                    "target_id": "444444444444444440",
                },
            },
            architecture_regressions_interaction(
                roles=[ADMIN_ROLE_ID],
                options=[
                    {
                        "type": 2,
                        "name": "timer",
                        "options": [
                            {
                                "type": 1,
                                "name": "remove",
                                "options": [
                                    {"type": 3, "name": "guild", "value": SOURCE}
                                ],
                            }
                        ],
                    }
                ],
            ),
            {
                **architecture_regressions_interaction(roles=[ADMIN_ROLE_ID]),
                "data": {
                    "type": 3,
                    "name": "gatcha remove",
                    "target_id": "444444444444444440",
                },
            },
            architecture_regressions_interaction(
                roles=[ADMIN_ROLE_ID],
                options=[
                    {
                        "type": 2,
                        "name": "channel",
                        "options": [{"type": 1, "name": "remove"}],
                    }
                ],
            ),
        ]
        expected_names = [
            "ping",
            "gatcha draw",
            "gatcha channel add",
            "gatcha timer config",
            "gatcha register",
            "gatcha timer remove",
            "gatcha remove",
            "gatcha channel remove",
        ]
        add_work(self.fixture.store)
        requests[3]["data"]["options"][0]["options"][0]["options"][0]["value"] = SOURCE
        for index, request in enumerate(requests):
            request["id"] = str(int(request["id"]) + index)
            queue = Mock()
            with (
                patch.object(
                    runtime, "aws", return_value=(self.repositories, queue, None)
                ),
                patch(
                    "adapters.outbound.discord.transport.Discord.acknowledge",
                    return_value=True,
                ) as ack,
                patch.dict(
                    os.environ, GATCHA_QUEUE_URL="queue", ALLOWED_GUILD_IDS=SOURCE
                ),
                patch("composition.execution_service", return_value=self.service),
                patch(
                    "adapters.inbound.discord.command_input.time.time",
                    return_value=architecture_regressions_NOW,
                ),
            ):
                self.assertIsNone(
                    architecture_regressions_dispatch(
                        request, self.config, interaction_dependencies()
                    )
                )
            queue.send_message.assert_not_called()
            expected_ack = (
                {"type": 5, "data": {"flags": 64}}
                if request["data"]["type"] == 3
                else {"type": 5}
            )
            self.assertEqual(ack.call_args.args[1], expected_ack)
            message = prepare(request, self.config, now=architecture_regressions_NOW)
            self.assertEqual(message["data"]["name"], expected_names[index])
            self.assertEqual(message["data"]["type"], request["data"]["type"])
            self.assertIsInstance(message["data"]["options"], dict)
            if index in (0, 1, 2, 4, 6, 7):
                self.assertEqual(message["data"]["options"], {})
            if index in (4, 6):
                self.assertEqual(
                    message["data"]["target_id"], request["data"]["target_id"]
                )
            if index == 5:
                self.assertEqual(
                    message["data"],
                    {
                        "type": 1,
                        "name": "gatcha timer remove",
                        "options": {"guild": SOURCE},
                    },
                )
            self.assertNotIn("version", message)
            self.assertEqual(message["kind"], "command")
            self.assertNotIn("source_guild_id", message)
            self.assertNotIn("slots", str(message))
            process(self.service, message)
            self.assertIs(self.history(request).status, Status.SUCCESS)
            if index == 5:
                timer = self.repositories.timers.find_by_guild(SOURCE)
                self.assertFalse(timer.active)
                self.assertEqual(timer.version, request["id"])
            queue.send_message.assert_not_called()  # No additional send during delegation.
        self.discord.post.assert_not_called()
        self.assertEqual(self.discord.reply.call_count, len(requests))

    def test_unsupported_commands_fail_only_in_command_history(self):
        data = [
            {"type": 1, "name": "gatcha"},
            {"type": 1, "name": "gatcha", "options": [{"type": 1, "name": "auto"}]},
            {
                "type": 1,
                "name": "gatcha",
                "options": [
                    {
                        "type": 2,
                        "name": "channel",
                        "options": [{"type": 1, "name": "unknown"}],
                    }
                ],
            },
            {"type": 1, "name": "ping", "options": [{"type": 1, "name": "draw"}]},
            {"type": 3, "name": "ping"},
            {"type": 1, "name": "gatcha", "options": [{"type": 1, "name": "register"}]},
        ]
        for index, value in enumerate(data):
            with self.subTest(data=value):
                request = {
                    **architecture_regressions_interaction(roles=[ADMIN_ROLE_ID]),
                    "data": value,
                    "id": str(777777777777777777 + index),
                }
                process(self.service, self.message(request))
                self.assertIs(self.history(request).status, Status.FAILED)
        self.discord.channel.assert_not_called()
        self.discord.post.assert_not_called()
        self.assertEqual(self.discord.reply.call_count, len(data))
        self.assertFalse(
            any(pk.startswith("GATCHA_HISTORY|") for pk, _ in self.fixture.store.items)
        )

    def test_invalid_timer_values_and_target_are_not_persisted_or_applied(self):
        request = fixtures.CommandFixture().timer_request()
        request["data"]["options"][0]["options"][0]["options"][2]["value"] = (
            "secret-day"
        )
        process(self.service, self.message(request))
        self.assertIs(self.history(request).status, Status.FAILED)
        self.assertIsNone(self.repositories.timers.find_by_guild(DEST))
        self.assertNotIn("secret-day", str(self.fixture.store.items))
        self.assertNotIn("test-token", str(self.fixture.store.items))
        self.discord.channel.assert_not_called()

    def test_ping_unknown_notification_retries_without_reexecuting_strategy_operation(
        self,
    ):
        request = architecture_regressions_interaction(name="ping")
        self.discord.reply.side_effect = UnknownDelivery("private timeout")
        with self.assertRaises(Retryable):
            process(self.service, self.message(request))
        self.assertIs(self.history(request).status, Status.NOTIFYING)
        self.discord.reply.side_effect = None
        process(self.service, self.message(request))
        self.assertIs(self.history(request).status, Status.SUCCESS)
        self.assertEqual(self.discord.reply.call_count, 2)

    def test_deadline_and_notification_retry_limit(self):
        request = architecture_regressions_interaction(name="ping")
        message = self.message(request)
        self.service.clock = lambda: architecture_regressions_NOW + 841
        self.service.notifier.clock = lambda: architecture_regressions_NOW + 841
        self.discord.reply.side_effect = Retryable("429")
        with self.assertRaises(Retryable):
            process(self.service, message)
        self.assertIs(self.history(request).status, Status.NOTIFYING)
        self.assertIs(self.history(request).completion_status, Status.EXPIRED)
        self.service.notifier.clock = lambda: architecture_regressions_NOW + 891
        process(self.service, message)
        self.discord.reply.assert_called_once()
        self.assertIs(self.history(request).status, Status.EXPIRED)
        self.assertEqual(self.history(request).result, "notification_expired")


class RecoveryLoggingTests(RecoveryLoggingFixture):
    def test_scheduled_outcomes_are_distinct_from_batch_acknowledgement(self):
        cases = (
            ("success", Status.SUCCESS, "completed"),
            ("timer_changed", Status.SKIPPED, "timer_changed"),
            ("expired", Status.EXPIRED, "deadline_exceeded"),
            ("rejected", Status.FAILED, "not_delivered"),
            ("unknown", Status.UNKNOWN, "discord_delivery_unknown"),
            ("retry", Status.RETRY, "retry_requested"),
        )
        for cause, status, reason in cases:
            with self.subTest(cause=cause):
                fixture = self.fixture()
                fixture.timer()
                value = job(
                    "auto",
                    job_id=JOB,
                    timer_version="old" if cause == "timer_changed" else "v1",
                )
                if cause == "expired":
                    value["deadline"] = architecture_regressions_NOW - 1
                    value["created_at"] = architecture_regressions_NOW - 300
                elif cause == "rejected":
                    fixture.discord.post.side_effect = transport.DiscordError(
                        403, 50013
                    )
                elif cause == "unknown":
                    fixture.discord.post.side_effect = UnknownDelivery(
                        "example send failure"
                    )
                elif cause == "retry":
                    fixture.discord.message.side_effect = Retryable("read_transport")
                with (
                    patch.object(runtime, "aws", return_value=(None, None, None)),
                    patch(
                        "composition.execution_service", return_value=fixture.service
                    ),
                    patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE),
                    self.assertLogs(level="INFO") as captured,
                ):
                    response = command_worker_handler.lambda_handler(
                        {"Records": [sqs_record(json.dumps(value))]}, None
                    )
                expected = (
                    [{"itemIdentifier": "sqs-record"}] if cause == "retry" else []
                )
                self.assertEqual(response, {"batchItemFailures": expected})
                (outcome,) = [
                    r
                    for r in captured.records
                    if r.getMessage() == "Scheduled command processing ended"
                ]
                self.assertEqual(
                    (outcome.business_status, outcome.reason), (status.value, reason)
                )
                self.assertEqual(outcome.retry_required, cause == "retry")
                self.assertEqual(fixture.state(JOB), status.value)
                batch = captured.records[-1]
                self.assertEqual(
                    (batch.processed_count, batch.failed_count),
                    (int(cause != "retry"), int(cause == "retry")),
                )
                fixture.discord.reply.assert_not_called()
                if cause in ("success", "unknown"):
                    with self.assertLogs(level="INFO") as duplicate:
                        process(fixture.service, value)
                    self.assertEqual(
                        duplicate.records[-1].business_status, status.value
                    )
                    fixture.discord.post.assert_called_once()

    def test_outcome_read_failure_does_not_change_success_or_mask_retry(self):
        for retry in (False, True):
            with self.subTest(retry=retry):
                fixture = self.fixture()
                fixture.timer()
                value = job("auto", job_id=JOB, timer_version="v1")
                error = Retryable("read_transport")
                if retry:
                    fixture.discord.message.side_effect = error
                saved_read = fixture.repositories.gatcha_history.find_by_job

                def read(identity):
                    record = saved_read(identity)
                    if record is not None and record.status in (
                        Status.SUCCESS,
                        Status.RETRY,
                    ):
                        raise RuntimeError("outcome read failed")
                    return record

                with (
                    patch.object(
                        fixture.repositories.gatcha_history,
                        "find_by_job",
                        side_effect=read,
                    ),
                    self.assertLogs(level="ERROR") as captured,
                ):
                    if retry:
                        with self.assertRaises(Retryable) as caught:
                            process(fixture.service, value)
                        self.assertIs(caught.exception, error)
                    else:
                        process(fixture.service, value)
                self.assertEqual(
                    captured.records[-1].getMessage(),
                    "Scheduled command outcome could not be read",
                )
                self.assertEqual(fixture.state(JOB), "RETRY" if retry else "SUCCESS")

    def test_busy_scheduled_job_preserves_the_saved_state_and_reports_retry(self):
        fixture = self.fixture()
        value = job("auto", job_id=JOB, timer_version="v1")
        fixture.repositories.gatcha_history.update(
            value, status=Status.SENDING, leaseUntil=architecture_regressions_NOW + 60
        )
        with self.assertLogs(level="WARNING") as captured, self.assertRaises(Retryable):
            process(fixture.service, value)
        outcome = captured.records[-1]
        self.assertEqual(
            (outcome.business_status, outcome.reason, outcome.retry_required),
            ("SENDING", "retry_requested", True),
        )
        self.assertEqual(fixture.state(JOB), "SENDING")
        fixture.discord.post.assert_not_called()

    def test_missing_outcome_does_not_hide_the_original_storage_failure(self):
        fixture = self.fixture()
        value = job("auto", job_id=JOB, timer_version="v1")
        error = RuntimeError("claim failed")
        with (
            patch.object(
                fixture.repositories.gatcha_history, "claim", side_effect=error
            ),
            self.assertLogs(level="WARNING") as captured,
            self.assertRaises(RuntimeError) as caught,
        ):
            process(fixture.service, value)
        self.assertIs(caught.exception, error)
        self.assertEqual(
            captured.records[-1].getMessage(),
            "Scheduled command outcome is unavailable",
        )
        self.assertFalse(hasattr(captured.records[-1], "business_status"))

    def test_unknown_routes_log_error_and_preserve_no_resend_behavior(self):
        for cause in (
            "send_unknown",
            "storage_failure",
            "expired_sending",
            "expired_details",
        ):
            with self.subTest(cause=cause):
                fixture = self.fixture()
                value = job(job_id=JOB)
                if cause.startswith("expired"):
                    fixture.repositories.gatcha_history.update(
                        value,
                        status=Status.DETAILS_SENDING
                        if cause == "expired_details"
                        else Status.SENDING,
                        leaseUntil=architecture_regressions_NOW - 1,
                    )
                else:
                    fixture.discord.reply.side_effect = (
                        UnknownDelivery if cause == "send_unknown" else RuntimeError
                    )("example send failure")
                with self.assertLogs(level="ERROR") as captured:
                    process(fixture.service, value)
                    process(fixture.service, value)
                self.assertTrue(
                    all(r.business_status == "UNKNOWN" for r in captured.records)
                )
                if not cause.startswith("expired"):
                    self.assertIn("example send failure", captured.output[0])
                    self.assertIsNotNone(captured.records[0].exc_info)
                self.assertEqual(
                    fixture.discord.reply.call_count,
                    0 if cause.startswith("expired") else 1,
                )
                fixture.discord.post.assert_not_called()
                self.assertEqual(fixture.state(JOB), "UNKNOWN")

    def test_notification_retries_and_expiration_do_not_reapply_business_operation(
        self,
    ):
        fixture = self.fixture()
        value = job("channel_add", job_id=JOB, guild=SOURCE)
        fixture.discord.reply.side_effect = UnknownDelivery(
            "example notification failure"
        )
        with self.assertLogs(level="WARNING") as captured, self.assertRaises(Retryable):
            process(fixture.service, value)
        self.assertIn("example notification failure", captured.output[0])
        self.assertEqual(captured.records[0].business_status, "SUCCESS")
        fixture.service.notifier.clock = lambda: architecture_regressions_NOW + 891
        with self.assertLogs(level="WARNING") as captured:
            process(fixture.service, value)
        self.assertIn("expired", captured.records[0].getMessage())
        self.assertEqual(captured.records[0].business_status, "SUCCESS")
        fixture.discord.reply.assert_called_once()
        fixture.discord.channel.assert_called_once()
        self.assertEqual(fixture.state(JOB), "SUCCESS")


class GatchaDeliveryTests(gatcha_DeliveryFixture):
    def test_duplicate_job_posts_and_records_history_only_once(self):
        add_work(self.store)
        process(self.service, job())
        process(self.service, job())
        self.assertEqual(self.discord.reply.call_count, 1)
        history = self.history()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["posted_message_id"], SENT)
        self.assertEqual(self.state(), "SUCCESS")

    def test_all_active_channels_contribute_each_registered_active_work_once(self):
        other_channel, disabled_channel = (
            str(int(gatcha_CHANNEL) + 1),
            str(int(gatcha_CHANNEL) + 2),
        )
        self.store.put(
            f"SOURCES|{SOURCE}", other_channel, channel_id=other_channel, active=True
        )
        self.store.put(
            f"SOURCES|{SOURCE}",
            disabled_channel,
            channel_id=disabled_channel,
            active=False,
        )
        expected = [
            add_work(self.store),
            add_work(self.store, 1),
            add_work(self.store, 2, channel=other_channel),
        ]
        add_work(self.store, 3, channel=disabled_channel)
        add_work(self.store, 4, active=False)
        add_work(self.store, 5, channel=str(int(gatcha_CHANNEL) + 3))
        other_source = str(int(SOURCE) + 10)
        self.store.put(
            f"SOURCES|{other_source}",
            gatcha_CHANNEL,
            channel_id=gatcha_CHANNEL,
            active=True,
        )
        add_work(self.store, 6, source=other_source)
        with patch.object(
            self.service.delivery, "choose_work", side_effect=lambda values: values[0]
        ) as choose_work:
            process(self.service, job())
        choices = choose_work.call_args.args[0]
        self.assertCountEqual([work.message_id for work in choices], expected)
        self.assertEqual(self.discord.message.call_count, 1)

    def test_selected_source_controls_work_lookup_channel_validation_and_url(self):
        other_source = str(int(SOURCE) + 10)
        self.store.put(
            f"SOURCES|{other_source}",
            gatcha_CHANNEL,
            channel_id=gatcha_CHANNEL,
            active=True,
        )
        identifier = add_work(self.store, 1, source=other_source)
        add_work(self.store)
        self.discord.channel.side_effect = lambda channel: {
            "id": channel,
            "guild_id": other_source,
            "type": 0,
        }
        self.service = Service(
            self.repositories,
            self.discord,
            self.lookup,
            other_source,
            {SOURCE, DEST},
            "https://a-i-t-c.com",
            clock=lambda: architecture_regressions_NOW,
            choose_work=lambda values: values[0],
        )
        process(self.service, job(source_guild_id=other_source))
        history = self.history(source=other_source)[0]
        self.assertEqual(history["message_id"], identifier)
        self.assertEqual(
            history["source_url"], source_url(other_source, gatcha_CHANNEL, identifier)
        )
        self.discord.guild_member.assert_called_once_with(other_source, AUTHOR)
        heading = self.discord.reply.call_args.args[1]["components"][0]["components"][
            0
        ]["components"][0]["content"]
        self.assertEqual(
            heading,
            f"# ✉️ AITC 作品ランダムガチャ 🎲\n🎲ガチャ結果\naliceさん (<@{AUTHOR}>) からの投稿\n"
            f"https://discord.com/channels/{other_source}/{gatcha_CHANNEL}/{identifier}",
        )
        self.assertEqual(self.history(), [])

    def test_original_guild_nickname_is_used_in_the_delivered_work(self):
        add_work(self.store)
        self.discord.guild_member.return_value = {"nick": "AITCの名前"}
        process(self.service, job())
        self.discord.guild_member.assert_called_once_with(SOURCE, AUTHOR)
        heading = self.discord.reply.call_args.args[1]["components"][0]["components"][
            0
        ]["components"][0]["content"]
        self.assertIn(
            f"\n🎲ガチャ結果\nAITCの名前さん (<@{AUTHOR}>) からの投稿\n", heading
        )
        self.assertEqual(self.state(), "SUCCESS")

    def test_temporary_guild_member_failure_retries_before_sending(self):
        add_work(self.store)
        self.discord.guild_member.side_effect = Retryable("member_lookup")
        with self.assertRaises(Retryable):
            process(self.service, job())
        self.assertEqual(self.state(), "RETRY")
        self.discord.reply.assert_not_called()

    def test_other_sources_and_destinations_do_not_exclude_current_works(self):
        ids = [add_work(self.store, i) for i in range(11)]
        for guild, source in ((DEST, str(int(SOURCE) + 10)), (SOURCE, SOURCE)):
            for i, identifier in enumerate(ids[:10]):
                self.store.put(
                    history_partition(guild, source, "MANUAL"),
                    f"{i:016d}|old",
                    **posting_item(identifier, guild=guild, source=source),
                )
        process(self.service, job())
        self.assertEqual(self.history()[0]["message_id"], ids[0])

    def test_failed_and_incomplete_attempts_do_not_count_as_recent_successes(self):
        ids = [add_work(self.store, i) for i in range(11)]
        pk = history_partition(DEST, SOURCE, "MANUAL")
        for i, status in enumerate(
            (
                "FAILED",
                "UNKNOWN",
                "EXPIRED",
                "SKIPPED",
                "RETRY",
                "RUNNING",
                "SENDING",
                "DELIVERED",
            )
        ):
            self.store.put(pk, f"{i:016d}|old", message_id=ids[0], status=status)
        process(self.service, job())
        self.assertEqual(self.history()[0]["message_id"], ids[0])

    def test_success_metadata_and_state_share_one_item_with_immutable_creation_time(
        self,
    ):
        identifier = add_work(self.store)
        self.service.clock = self.service.delivery.clock = lambda: (
            architecture_regressions_NOW + 30
        )
        process(self.service, job())
        record = self.store.get_job(job())
        self.assertEqual(record["timestamp"], architecture_regressions_NOW * 1000)
        self.assertEqual(
            record["SK"], f"{architecture_regressions_NOW * 1000:016d}|job1"
        )
        self.assertEqual(
            record["posted_timestamp_ms"], (architecture_regressions_NOW + 30) * 1000
        )
        self.assertEqual(record["source_channel_id"], gatcha_CHANNEL)
        self.assertEqual(
            record["source_url"], source_url(SOURCE, gatcha_CHANNEL, identifier)
        )
        self.assertEqual(record["status"], "SUCCESS")
        self.assertNotIn("history", record)
        self.assertNotIn("token", record)
        self.assertNotIn("test-token", str(self.store.items))

    def test_worker_reads_status_from_history_and_does_not_repeat_a_delivered_job(self):
        add_work(self.store)
        session = Mock()
        session.client.return_value.get_parameter.return_value = {
            "Parameter": {"Type": "SecureString", "Value": "bot-token"}
        }
        from adapters.inbound.discord.command_input import prepare

        message = prepare(
            architecture_regressions_interaction(
                options=[{"type": 1, "name": "draw"}], guild=DEST
            ),
            Config(APP, b"", frozenset({SOURCE, DEST})),
            now=architecture_regressions_NOW,
        )
        event = {
            "Records": [
                {
                    "messageId": "sqs-id",
                    "eventSource": "aws:sqs",
                    "body": json.dumps(message),
                }
            ]
        }
        with (
            patch.object(
                runtime, "settings", return_value=(SOURCE, "https://a-i-t-c.com")
            ),
            patch.object(
                runtime, "aws", return_value=(self.repositories, None, session)
            ),
            patch(
                "adapters.outbound.discord.transport.Discord", return_value=self.discord
            ),
            patch.object(runtime, "member_mappings", return_value=self.lookup),
            patch("composition.execution_service", return_value=self.service),
            patch.dict(
                os.environ,
                ALLOWED_GUILD_IDS=f"{SOURCE},{DEST}",
                BOT_TOKEN_PARAMETER_NAME="/bot/token",
            ),
        ):
            for _ in range(2):
                self.assertEqual(
                    command_worker_handler.lambda_handler(event, None),
                    {"batchItemFailures": []},
                )
        self.assertEqual(self.discord.reply.call_count, 1)
        self.assertEqual(
            self.repositories.slash_commands_history.find_by_job(
                message_identity(message)
            ).status,
            Status.SUCCESS,
        )

    def test_manual_and_automatic_histories_are_independent(self):
        ids = [add_work(self.store, i) for i in range(11)]
        for i, identifier in enumerate(ids[:10]):
            self.store.put(
                history_partition(DEST, SOURCE, "MANUAL"),
                f"{i:016d}|old",
                **posting_item(identifier),
            )
        self.timer()
        process(self.service, job("auto", timer_version="v1"))
        self.assertEqual(self.history("AUTO")[0]["message_id"], ids[0])
        process(self.service, job(job_id="manual"))
        self.assertEqual(self.history()[0]["message_id"], ids[10])

    def test_manual_draws_can_run_repeatedly_at_the_same_time_in_different_channels(
        self,
    ):
        add_work(self.store)
        self.service.clock = self.service.delivery.clock = Mock(
            return_value=architecture_regressions_NOW + 0.25
        )
        for index in range(3):
            identifier = f"user-{index}"
            process(
                self.service,
                job(job_id=identifier, channel_id=str(int(gatcha_CHANNEL) + index)),
            )
            self.assertEqual(self.state(identifier), "SUCCESS")
        self.assertEqual(len(self.history()), 3)
        self.assertEqual(self.discord.reply.call_count, 3)
        self.assertFalse(any(pk.startswith("COOLDOWN#") for pk, _ in self.store.items))

    def test_legacy_manual_cooldown_records_do_not_block_draws(self):
        add_work(self.store)
        self.store.put(
            f"COOLDOWN#{DEST}",
            "MANUAL",
            nextAt=architecture_regressions_NOW + 3600,
            jobId="old-job",
        )
        process(self.service, job())
        self.assertEqual(len(self.history()), 1)
        self.assertEqual(self.state(), "SUCCESS")
        self.assertEqual(
            self.store.get(f"COOLDOWN#{DEST}", "MANUAL")["jobId"], "old-job"
        )

    def test_deleted_message_is_retained_disabled_and_redrawn(self):
        first, second = add_work(self.store), add_work(self.store, 1)
        normal = self.discord.message.side_effect
        self.discord.message.side_effect = lambda channel, identifier: (
            (_ for _ in ()).throw(DiscordError(404, 10008))
            if identifier == first
            else normal(channel, identifier)
        )
        process(self.service, job())
        self.assertFalse(
            self.store.get(f"WORKS|{SOURCE}", f"{gatcha_CHANNEL}|{first}")["active"]
        )
        self.assertEqual(self.history()[0]["message_id"], second)

    def test_deleted_work_reduces_live_count_and_releases_recent_history_at_ten_works(
        self,
    ):
        identifiers = [add_work(self.store, i) for i in range(11)]
        for i, identifier in enumerate(identifiers[:10]):
            self.store.put(
                history_partition(DEST, SOURCE, "MANUAL"),
                f"{i:016d}|old",
                **posting_item(identifier),
            )
        normal = self.discord.message.side_effect
        self.discord.message.side_effect = lambda channel, identifier: (
            (_ for _ in ()).throw(DiscordError(404, 10008))
            if identifier == identifiers[10]
            else normal(channel, identifier)
        )
        with patch.object(
            self.service.delivery, "choose_work", side_effect=lambda values: values[0]
        ):
            process(self.service, job())
        self.assertEqual(self.state(), "SUCCESS")
        self.assertEqual(self.discord.message.call_count, 2)
        self.assertFalse(
            self.store.get(f"WORKS|{SOURCE}", f"{gatcha_CHANNEL}|{identifiers[10]}")[
                "active"
            ]
        )
        self.assertEqual(self.history()[0]["message_id"], identifiers[0])

    def test_large_video_is_shown_by_cdn_url_without_upload(self):
        identifier = add_work(self.store)
        normal = self.discord.message.side_effect
        self.discord.message.side_effect = lambda *args: {
            **normal(*args),
            "content": "",
            "attachments": [
                {
                    "id": "888888888888888888",
                    "size": 100 * 1024 * 1024,
                    "filename": "large.mp4",
                    "content_type": "video/mp4",
                    "url": f"https://cdn.discordapp.com/attachments/{gatcha_CHANNEL}/{identifier}/large.mp4",
                }
            ],
        }
        process(self.service, job())
        self.discord.attachments.assert_called_once()
        self.discord.reply.assert_called_once()
        self.assertEqual(len(self.discord.reply.call_args.args), 3)
        outgoing = self.discord.reply.call_args.args[1]
        self.assertNotIn("message_reference", outgoing)
        self.assertEqual(outgoing["flags"], 32768)
        self.assertEqual(self.discord.reply.call_args.args[2], [])
        self.assertNotIn("attachments", outgoing)
        self.assertEqual(self.state(), "SUCCESS")

    def test_retry_rechecks_a_previously_skipped_work_without_persisting_skip_ids(self):
        first = add_work(self.store)
        add_work(self.store, 1)
        normal = self.discord.message.side_effect
        self.discord.message.side_effect = lambda channel, identifier: (
            {**normal(channel, identifier), "content": ""}
            if identifier == first
            else normal(channel, identifier)
        )
        self.discord.guild_member.side_effect = [Retryable(), None]
        with self.assertRaises(Retryable):
            process(self.service, job())
        self.assertEqual(self.state(), "RETRY")
        self.assertNotIn("skipped", self.store.get_job(job()))
        self.discord.message.side_effect = normal
        process(self.service, job())
        self.assertEqual(self.history()[0]["message_id"], first)
        self.assertNotIn("action", self.store.get_job(job()))
        self.assertNotIn("skipped", self.store.get_job(job()))
        self.discord.reply.assert_called_once()

    def test_send_rejection_for_size_redraws_without_persistent_disabling(self):
        first, second = add_work(self.store), add_work(self.store, 1)
        self.discord.reply.side_effect = [TooLarge(), {"id": SENT}]
        process(self.service, job())
        self.assertEqual(self.history()[0]["message_id"], second)
        self.assertTrue(
            self.store.get(f"WORKS|{SOURCE}", f"{gatcha_CHANNEL}|{first}")["active"]
        )

    def test_unknown_delivery_is_never_resent_or_added_to_success_history(self):
        add_work(self.store)
        self.discord.reply.side_effect = UnknownDelivery()
        process(self.service, job())
        process(self.service, job())
        self.assertEqual(self.discord.reply.call_count, 1)
        self.assertEqual(self.state(), "UNKNOWN")
        self.discord.post.assert_not_called()
        self.assertEqual(self.history(), [])
        record = self.store.get_job(job())
        self.assertEqual(record["PK"], history_partition(DEST, SOURCE, "MANUAL"))
        self.assertEqual(record["status"], "UNKNOWN")
        self.assertNotIn("posted_message_id", record)

    def test_worker_interrupted_during_send_becomes_unknown_after_lease(self):
        self.store.update_job(
            job(), status=Status.SENDING, leaseUntil=architecture_regressions_NOW - 1
        )
        process(self.service, job())
        self.assertEqual(self.state(), "UNKNOWN")
        self.discord.reply.assert_not_called()

    def test_completed_send_recovers_history_after_storage_failure_without_resend(self):
        add_work(self.store)
        history = self.repositories.gatcha_history
        with patch.object(history, "complete_delivery", side_effect=Retryable()):
            with self.assertRaises(Retryable):
                process(self.service, job())
        self.assertEqual(self.state(), "DELIVERED")
        self.discord.reply.assert_called_once()
        process(self.service, job())
        self.discord.post.assert_not_called()
        self.discord.reply.assert_called_once()
        self.assertEqual(len(self.history()), 1)

    def test_auto_deadline_and_timer_change_prevent_late_or_stale_posts(self):
        add_work(self.store)
        self.timer("new")
        process(self.service, job("auto", timer_version="old"))
        self.assertEqual(self.state(), "SKIPPED")
        process(
            self.service,
            job(
                "auto",
                job_id="late",
                timer_version="new",
                deadline=architecture_regressions_NOW - 1,
            ),
        )
        self.assertEqual(self.state("late"), "EXPIRED")
        self.discord.post.assert_not_called()

    def test_changing_timer_source_while_preparing_work_prevents_delivery(self):
        add_work(self.store)
        self.timer()

        def change_source(*args):
            self.store.items["TIMERS", f"GUILD#{DEST}"]["source_guild_id"] = str(
                int(SOURCE) + 10
            )
            return None

        self.lookup.resolve.side_effect = change_source
        process(self.service, job("auto", timer_version="v1"))
        self.assertEqual(self.state(), "SKIPPED")
        self.discord.post.assert_not_called()

    def test_channel_removal_preserves_registered_works(self):
        identifier = add_work(self.store)
        self.store.put(
            f"SOURCES|{SOURCE}", gatcha_CHANNEL, channel_id=gatcha_CHANNEL, active=False
        )
        process(self.service, job())
        self.assertEqual(self.state(), "FAILED")
        self.assertTrue(
            self.store.get(f"WORKS|{SOURCE}", f"{gatcha_CHANNEL}|{identifier}")[
                "active"
            ]
        )

    def test_threads_cannot_be_registered_as_sources(self):
        self.discord.channel.return_value = {
            "id": gatcha_CHANNEL,
            "guild_id": SOURCE,
            "type": 11,
        }
        self.discord.channel.side_effect = None
        process(self.service, job("channel_add", guild=SOURCE))
        self.assertEqual(self.state(), "FAILED")

    def test_missing_web_member_still_delivers_work_without_profile_button(self):
        add_work(self.store)
        self.lookup.resolve.return_value = None
        process(self.service, job())
        outgoing = self.discord.reply.call_args.args[1]
        self.assertEqual(len(outgoing["components"][0]["components"]), 4)
        self.assertEqual(self.state(), "SUCCESS")

    def test_master_table_failure_retries_before_posting_and_recovery_uses_the_mapping(
        self,
    ):
        add_work(self.store)
        master = MemoryTable()
        repository = MemberMappingRepository(table=master)
        repository.save(MemberMapping(AUTHOR, "alice"))
        self.service.delivery.preparer.lookup = repository
        with patch.object(
            master,
            "get_item",
            side_effect=ClientError(
                {"Error": {"Code": "AccessDeniedException"}}, "GetItem"
            ),
        ):
            with self.assertRaises(ClientError):
                process(self.service, job())
        self.assertEqual(self.state(), "RETRY")
        self.discord.reply.assert_not_called()
        process(self.service, job())
        self.assertEqual(self.state(), "SUCCESS")
        outgoing = self.discord.reply.call_args.args[1]
        self.assertTrue(
            outgoing["components"][0]["components"][-1]["accessory"]["url"].endswith(
                "profile?id=alice"
            )
        )

    def test_timer_config_replaces_all_slots_and_timer_remove_stops_it(self):
        self.discord.channel.side_effect = lambda channel: {
            "id": channel,
            "guild_id": DEST,
            "type": 0,
        }
        self.store.put(
            "TIMERS",
            f"GUILD#{DEST}",
            guild_id=DEST,
            channel_id=gatcha_CHANNEL,
            version="old",
            slots=[{"day": 0, "hour": 9}, {"day": 4, "hour": 18}],
        )
        slots = [{"day": 6, "hour": 23}]
        process(
            self.service,
            job(
                "timer_config",
                guild=SOURCE,
                args={"guild": DEST, "channel": gatcha_CHANNEL, "slots": slots},
            ),
        )
        configured = self.store.get("TIMERS", f"GUILD#{DEST}")
        self.assertEqual(configured["slots"], slots)
        self.assertEqual(configured["version"], "job1")
        self.assertEqual(configured["source_guild_id"], SOURCE)
        self.assertIn("週1枠", self.discord.reply.call_args.args[1]["content"])
        process(
            self.service,
            job("timer_remove", job_id="remove", guild=SOURCE, args={"guild": DEST}),
        )
        self.assertFalse(self.store.get("TIMERS", f"GUILD#{DEST}")["active"])
        self.assertNotIn("slots", self.store.get("TIMERS", f"GUILD#{DEST}"))

    def test_register_requires_channel_allowlist_and_url_is_built_at_delivery(self):
        identifier = "444444444444444444"
        process(
            self.service, job("register", guild=SOURCE, args={"message_id": identifier})
        )
        work = self.store.get(f"WORKS|{SOURCE}", f"{gatcha_CHANNEL}|{identifier}")
        self.assertTrue(work["active"])
        self.assertNotIn("source_url", work)
        self.store.put(
            f"SOURCES|{SOURCE}", gatcha_CHANNEL, channel_id=gatcha_CHANNEL, active=False
        )
        process(
            self.service,
            job(
                "register",
                job_id="denied",
                guild=SOURCE,
                args={"message_id": identifier},
            ),
        )
        self.assertEqual(self.state("denied"), "FAILED")

    def test_busy_guild_is_retried_before_preparing_delivery(self):
        self.repositories.delivery_locks.acquire(
            DEST, SOURCE, "MANUAL", "another-job", architecture_regressions_NOW
        )
        with self.assertRaises(Retryable):
            process(self.service, job())
        self.assertEqual(self.state(), "RETRY")
        self.discord.message.assert_not_called()
        self.discord.reply.assert_not_called()

    def test_temporary_read_failure_retries_without_disabling_work(self):
        identifier = add_work(self.store)
        self.discord.message.side_effect = Retryable("read timeout")
        with self.assertRaises(Retryable):
            process(self.service, job())
        self.assertTrue(
            self.store.get(f"WORKS|{SOURCE}", f"{gatcha_CHANNEL}|{identifier}")[
                "active"
            ]
        )
        self.assertEqual(self.state(), "RETRY")
        self.discord.reply.assert_not_called()

    def test_empty_or_unreadable_content_does_not_publish_header_only(self):
        add_work(self.store)
        self.discord.message.side_effect = lambda channel, identifier: {
            "id": identifier,
            "channel_id": channel,
            "content": "",
            "attachments": [],
        }
        process(self.service, job())
        self.assertEqual(self.history(), [])
        self.assertNotIn("components", self.discord.reply.call_args.args[1])

    def test_older_queued_config_cannot_restore_a_removed_timer(self):
        process(
            self.service,
            job(
                "timer_remove",
                job_id="777777777777777779",
                guild=SOURCE,
                args={"guild": DEST},
            ),
        )
        self.discord.channel.side_effect = lambda channel: {
            "id": channel,
            "guild_id": DEST,
            "type": 0,
        }
        process(
            self.service,
            job(
                "timer_config",
                job_id="777777777777777778",
                guild=SOURCE,
                args={
                    "guild": DEST,
                    "channel": gatcha_CHANNEL,
                    "slots": [{"day": 0, "hour": 9}],
                },
            ),
        )
        self.assertFalse(self.store.get("TIMERS", f"GUILD#{DEST}")["active"])

    def test_older_channel_add_cannot_undo_newer_channel_removal(self):
        process(
            self.service,
            job("channel_remove", job_id="777777777777777779", guild=SOURCE),
        )
        process(
            self.service, job("channel_add", job_id="777777777777777778", guild=SOURCE)
        )
        self.assertFalse(self.store.get(f"SOURCES|{SOURCE}", gatcha_CHANNEL)["active"])

    def test_remove_before_queued_register_keeps_work_excluded(self):
        identifier = "444444444444444444"
        process(
            self.service,
            job(
                "remove",
                job_id="777777777777777779",
                guild=SOURCE,
                args={"message_id": identifier},
            ),
        )
        process(
            self.service,
            job(
                "register",
                job_id="777777777777777778",
                guild=SOURCE,
                args={"message_id": identifier},
            ),
        )
        self.assertFalse(
            self.store.get(f"WORKS|{SOURCE}", f"{gatcha_CHANNEL}|{identifier}")[
                "active"
            ]
        )

    def test_slash_commands_history_is_separate_idempotent_and_has_no_token(self):
        request = job("channel_add", guild=SOURCE)
        process(self.service, request)
        process(self.service, request)
        self.assertEqual(self.discord.reply.call_count, 1)
        record = self.store.get_job(request)
        self.assertEqual(record["PK"], f"SLASH_COMMANDS_HISTORY|{SOURCE}")
        self.assertEqual(
            record["action"], {"command": "gatcha", "sub_command": "channel add"}
        )
        self.assertEqual(record["status"], "SUCCESS")
        self.assertNotIn("token", record)
        self.assertEqual(self.history(), [])


class DeliveryTests(gatcha_components_v2_DeliveryFixture):
    def test_one_multipart_original_reply_contains_entire_result(self):
        original = message(
            attachments=[
                attachment(),
                attachment("clip.mp4", "video/mp4"),
                attachment("manual.pdf", "application/pdf"),
                attachment("song.mp3", "audio/mpeg"),
            ]
        )
        self.discord.message.side_effect = None
        self.discord.message.return_value = original
        client = Discord("bot-token")
        self.discord.attachments.side_effect = client.attachments
        from adapters.outbound.discord.gateway import (
            DiscordWorkPublisher,
            DiscordInteractionResponder,
        )

        self.service.delivery.publisher = DiscordWorkPublisher(client)
        self.service.notifier.responder = DiscordInteractionResponder(client)
        requests = []

        def network(host, method, path, headers, body=None, **kwargs):
            requests.append((host, method, path, headers, body))
            if host != "discord.com":
                return 200, b"file-data"
            return 200, json.dumps({"id": SENT}).encode()

        with patch("adapters.outbound.discord.transport.request", side_effect=network):
            process(self.service, job())
            process(self.service, job())
        public = [r for r in requests if r[1] == "PATCH"]
        downloads = [r for r in requests if r[0] != "discord.com"]
        self.assertEqual(len(public), 1)
        self.assertEqual(len(downloads), 2)
        _, _, path, headers, body = public[0]
        self.assertEqual(path, f"/api/v10/webhooks/{APP}/test-token/messages/@original")
        self.assertNotIn("Authorization", headers)
        outgoing, files = decode_request(headers, body)
        self.assertEqual(outgoing["flags"], 32768)
        self.assertEqual(outgoing["allowed_mentions"], {"parse": []})
        self.assertNotIn("nonce", outgoing)
        self.assertNotIn("enforce_nonce", outgoing)
        self.assertNotIn("message_reference", outgoing)
        self.assertIsNone(outgoing["content"])
        self.assertEqual(outgoing["embeds"], [])
        self.assertIsNone(outgoing["poll"])
        self.assertEqual(
            [file.get_filename() for file in files], ["2-manual.pdf", "3-song.mp3"]
        )
        self.assertTrue(
            all(file.get_payload(decode=True) == b"file-data" for file in files)
        )
        parts = outgoing["components"][0]["components"]
        self.assertEqual(parts[2]["content"], original["content"])
        self.assertEqual(
            [item["media"]["url"] for item in parts[3]["items"]],
            [item["url"] for item in original["attachments"][:2]],
        )
        self.assertIn("元の投稿日時", parts[6]["content"])
        self.assertFalse(any(r[1] == "POST" for r in requests))
        saved = self.fixture.store.get_job(job())
        self.assertEqual(saved["status"], "SUCCESS")
        for obsolete in ("details_payload_json", "details_message_id", "token"):
            self.assertNotIn(obsolete, saved)
        self.assertNotIn("file-data", str(saved))
        self.assertNotIn(original["content"], str(saved))

    def test_auto_is_also_one_components_post_without_private_notification(self):
        self.fixture.timer()
        request = job("auto", timer_version="v1")
        process(self.service, request)
        process(self.service, request)
        self.discord.post.assert_called_once()
        self.assertEqual(self.discord.post.call_args.args[1]["flags"], 32768)
        self.assertNotIn("message_reference", self.discord.post.call_args.args[1])
        self.discord.reply.assert_not_called()

    def test_history_completion_retry_does_not_resend_reply_or_download_files(self):
        with patch.object(
            self.fixture.repositories.gatcha_history,
            "complete_delivery",
            side_effect=Retryable(),
        ):
            with self.assertRaises(Retryable):
                process(self.service, job())
        process(self.service, job())
        self.discord.reply.assert_called_once()
        self.discord.post.assert_not_called()
        self.discord.attachments.assert_called_once()
        self.assertEqual(self.fixture.state(), "SUCCESS")

    def test_unknown_public_send_stops_resends(self):
        self.discord.reply.side_effect = UnknownDelivery()
        with self.assertLogs(level="ERROR"):
            process(self.service, job())
        process(self.service, job())
        self.assertEqual(self.fixture.state(), "UNKNOWN")
        self.discord.reply.assert_called_once()
        self.discord.post.assert_not_called()

    def test_unavailable_file_skips_candidate_without_disabling_registration(self):
        second = add_work(self.fixture.store, 1)
        self.discord.attachments.side_effect = [WorkUnavailable(), []]
        process(self.service, job())
        self.assertEqual(self.fixture.history()[0]["message_id"], second)
        self.assertTrue(
            self.fixture.repositories.works.find_by_id(
                SOURCE, gatcha_CHANNEL, self.selected
            ).active
        )
        self.discord.reply.assert_called_once()

    def test_attachment_budget_failure_retries_before_public_send(self):
        self.discord.attachments.side_effect = Retryable("preparation_budget")
        with self.assertRaises(Retryable):
            process(self.service, job())
        self.assertEqual(self.fixture.state(), "RETRY")
        self.discord.post.assert_not_called()
        self.discord.reply.assert_not_called()

    def test_copyable_text_on_messages_not_supported_by_native_forward_is_included(
        self,
    ):
        self.discord.message.side_effect = None
        self.discord.message.return_value = message(type=6, poll={})
        process(self.service, job())
        self.assertEqual(self.fixture.state(), "SUCCESS")
        self.assertEqual(
            self.discord.reply.call_args.args[1]["components"][0]["components"][2][
                "content"
            ],
            message()["content"],
        )

    def test_old_delivered_job_never_creates_a_second_public_post(self):
        self.fixture.store.update_job(
            job(), status=Status.DELIVERED, posted_message_id=SENT
        )
        process(self.service, job())
        self.assertEqual(self.fixture.state(), "SUCCESS")
        self.discord.post.assert_not_called()
        self.discord.reply.assert_not_called()

    def test_old_details_sending_job_becomes_unknown_after_lease_without_posting(self):
        self.fixture.store.update_job(
            job(),
            status=Status.DETAILS_SENDING,
            leaseUntil=architecture_regressions_NOW - 1,
            posted_message_id=SENT,
        )
        process(self.service, job())
        self.assertEqual(self.fixture.state(), "UNKNOWN")
        self.discord.post.assert_not_called()


class DiscordFailureTests(DiscordFailureFixture):
    def test_rejection_logs_exception_and_displays_specific_guidance(self):
        cases = (
            (400, 50035, "送信形式", "invalid_request"),
            (401, 0, "Bot Token", "authentication_failed"),
            (403, 50013, "権限", "access_denied"),
            (404, 10003, "見つかりません", "not_found"),
            (405, 0, "Discord API", "rejected"),
        )
        for status, code, guidance, reason in cases:
            with self.subTest(status=status):
                fixture = self.fixture()
                fixture.discord.reply.side_effect = [
                    DiscordError(status, code),
                    {"id": "666666666666666666"},
                ]
                with self.assertLogs(level="ERROR") as captured:
                    process(fixture.service, job())
                log = "\n".join(captured.output)
                record = captured.records[0]
                self.assertEqual(
                    record.exc_info[0].__name__, "ExternalOperationRejected"
                )
                self.assertEqual(record.reason, reason)
                self.assertEqual(record.business_status, "FAILED")
                self.assertNotIn("job_id", vars(record))
                self.assertNotIn("test-token", log)
                self.assertIn(
                    guidance, fixture.discord.reply.call_args.args[1]["content"]
                )
                self.assertEqual(fixture.state(), "FAILED")
                self.assertEqual(fixture.history(), [])
                process(fixture.service, job())
                fixture.discord.post.assert_not_called()
                self.assertEqual(fixture.discord.reply.call_count, 2)

    def test_bad_request_notification_retry_does_not_repeat_public_send(self):
        fixture = self.fixture()
        fixture.discord.reply.side_effect = [DiscordError(400, 50035), Retryable()]
        with self.assertLogs(level="ERROR"), self.assertRaises(Retryable):
            process(fixture.service, job())
        self.assertEqual(fixture.state(), "NOTIFYING")
        notification = fixture.discord.reply.call_args.args[1]
        fixture.discord.reply.side_effect = None
        process(fixture.service, job())
        fixture.discord.post.assert_not_called()
        self.assertEqual(fixture.discord.reply.call_count, 3)
        self.assertEqual(fixture.discord.reply.call_args.args[1], notification)
        self.assertEqual(fixture.state(), "FAILED")


class ConsumerContractTests(ConsumerContractFixture):
    def test_worker_handles_semantic_errors_without_discord_error_attributes(self):
        for reason in RejectionReason:
            fixture = usecase_fixtures.CommandExecutorFixture()
            fixture.setUp()
            fixture.operation.side_effect = ExternalOperationRejected(reason)
            with (
                self.subTest(reason=reason),
                self.assertLogs(
                    "application.services.command_executor", "ERROR"
                ) as logs,
            ):
                fixture.execute()
            self.assertIs(fixture.execution.record.status, Status.FAILED)
            self.assertEqual(logs.records[0].reason, reason.value)
            self.assertIsNotNone(logs.records[0].exc_info)
            self.assertNotIn("discord_status", "\n".join(logs.output))


class PublicReplyTests(unittest.TestCase):
    def test_each_slash_result_and_business_error_edits_its_public_original_response(
        self,
    ):
        def channel(action: str, roles: tuple[str, ...] = (ADMIN_ROLE_ID,)) -> dict:
            """登録元チャンネルを操作するリクエストを作る。"""
            return architecture_regressions_interaction(
                roles=roles,
                options=[
                    {
                        "type": 2,
                        "name": "channel",
                        "options": [{"type": 1, "name": action}],
                    }
                ],
            )

        timer = fixtures.CommandFixture().timer_request()
        timer["data"]["options"][0]["options"][0]["options"][0]["value"] = SOURCE
        invalid_timer = fixtures.CommandFixture().timer_request(day="INVALID")
        cases = [
            (
                architecture_regressions_interaction(name="ping"),
                Status.SUCCESS,
                False,
                "Pong!",
            ),
            (
                architecture_regressions_interaction(
                    options=[{"type": 1, "name": "draw"}]
                ),
                Status.SUCCESS,
                True,
                None,
            ),
            (channel("add"), Status.SUCCESS, False, "登録元に追加"),
            (channel("remove"), Status.SUCCESS, False, "抽選対象から外"),
            (timer, Status.SUCCESS, False, "週1枠"),
            (
                architecture_regressions_interaction(
                    roles=(ADMIN_ROLE_ID,),
                    options=[
                        {
                            "type": 2,
                            "name": "timer",
                            "options": [
                                {
                                    "type": 1,
                                    "name": "remove",
                                    "options": [
                                        {"type": 3, "name": "guild", "value": SOURCE}
                                    ],
                                }
                            ],
                        }
                    ],
                ),
                Status.SUCCESS,
                False,
                None,
            ),
            (channel("add", roles=()), Status.FAILED, False, "指定管理者ロール"),
            (invalid_timer, Status.FAILED, False, "曜日"),
        ]
        for incoming, status, components, text in cases:
            with self.subTest(command=incoming["data"], status=status):
                fixture = fixtures.DeliveryFixture()
                fixture.setUp()
                self.addCleanup(fixture.doCleanups)
                add_work(fixture.store)
                client = Discord("")
                fixture.service.delivery.publisher = DiscordWorkPublisher(client)
                fixture.service.notifier.responder = DiscordInteractionResponder(client)
                config = Config(APP, b"0" * 32, frozenset({SOURCE, DEST}))
                dependencies = InteractionDependencies(
                    IntakeDependencies(
                        lambda request, config: prepare(
                            request, config, now=architecture_regressions_NOW
                        ),
                        lambda: fixture.repositories.slash_commands_history,
                        lambda: fixture.service,
                        DiscordInteractionResponder(client),
                    )
                )
                calls = []

                def network(host, method, path, headers, body, **kwargs):
                    calls.append((method, path, headers, json.loads(body)))
                    return (
                        (204, b"")
                        if path.endswith("/callback")
                        else (200, json.dumps({"id": SENT}).encode())
                    )

                with patch(
                    "adapters.outbound.discord.transport.request", side_effect=network
                ):
                    self.assertIsNone(
                        architecture_regressions_dispatch(
                            incoming, config, dependencies
                        )
                    )
                    value = prepare(incoming, config, now=architecture_regressions_NOW)
                    process(fixture.service, value)
                    process(fixture.service, value)
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[0][0], "POST")
                self.assertEqual(calls[0][3], {"type": 5})
                method, path, headers, result = calls[1]
                self.assertEqual(
                    (method, path),
                    (
                        "PATCH",
                        f"/api/v10/webhooks/{APP}/{incoming['token']}/messages/@original",
                    ),
                )
                self.assertNotIn("Authorization", headers)
                self.assertFalse(result.get("flags", 0) & 64)
                self.assertEqual("components" in result, components)
                if text is not None:
                    self.assertIn(text, result["content"])
                self.assertEqual(result["allowed_mentions"], {"parse": []})
                audit = fixture.repositories.slash_commands_history.find_by_job(
                    history_job(incoming)
                )
                self.assertIs(audit.status, status)
                self.assertNotIn(incoming["token"], str(fixture.store.items))

    def test_planned_draws_keep_their_own_reply_credentials(self):
        fixture = fixtures.DeliveryFixture()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        config = Config(APP, b"", frozenset({SOURCE, DEST}))
        plans = []
        for index in range(2):
            incoming = architecture_regressions_interaction(
                options=[{"type": 1, "name": "draw"}]
            )
            incoming.update(
                id=str(int(incoming["id"]) + index), token=f"private-token-{index}"
            )
            request = worker_input(
                prepare(incoming, config, now=architecture_regressions_NOW)
            )
            plans.append(
                fixture.service.dispatcher.execute(
                    CommandContext(request.job, request.command, request.action)
                )
            )
        with patch.object(fixture.service.delivery, "deliver") as deliver:
            for plan in reversed(plans):
                plan.run(Mock())
        self.assertEqual(
            [call.args[0]["token"] for call in deliver.call_args_list],
            ["private-token-1", "private-token-0"],
        )
        self.assertEqual(
            [call.args[0]["id"] for call in deliver.call_args_list],
            [plan.job["id"] for plan in reversed(plans)],
        )


class DirectExecutionSafetyTests(CommandExecutorFixture):
    def request(self):
        from application.dto.command_execution_dto import CommandExecutionInput
        from adapters.inbound.discord.command_mapper import to_command

        return CommandExecutionInput(
            self.message,
            to_command(self.message["data"]),
            action=CommandAction("ping", ""),
        )

    def test_exhausted_budget_fails_without_running_operation(self):
        self.usecase.execute(self.request(), exhausted=True, retry_unexpected=False)
        self.operation.assert_not_called()
        self.assertIs(self.execution.record.status, Status.FAILED)
        self.assertIn("再実行", self.execution.record.notification_text)
        self.assertEqual(self.execution.record.result, "retry_exhausted")

    def test_exhaustion_preserves_saved_success_notification(self):
        self.execution.begin_notification(
            "saved result", Status.SUCCESS, result="completed"
        )
        self.usecase.execute(self.request(), exhausted=True, retry_unexpected=False)
        self.operation.assert_not_called()
        self.assertIs(self.execution.record.status, Status.SUCCESS)
        self.assertEqual(self.execution.record.notification_text, "saved result")

    def test_ambiguous_operation_failure_stops_future_duplicate_execution(self):
        self.operation.side_effect = RuntimeError("storage outcome unknown")
        with self.assertRaises(RuntimeError):
            self.usecase.execute(self.request(), retry_unexpected=False)
        self.assertIs(self.execution.record.status, Status.UNKNOWN)
        self.usecase.execute(self.request(), retry_unexpected=False)
        self.operation.assert_called_once()


class UseCaseDependencyTests(unittest.TestCase):
    def test_imports_without_aws_discord_adapters_or_environment_configuration(self):
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from application.services.command_executor import CommandExecutor; "
            ""
            "assert not any(name.split('.')[0] in "
            "{'boto3', 'botocore', 'cryptography', 'adapters', 'discord_bot', 'composition'} "
            "for name in sys.modules)"
        )
        subprocess.run(
            [sys.executable, "-c", code, str(LAMBDA)],
            check=True,
            capture_output=True,
            text=True,
        )


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "application/services/command_executor.py",
            {"adapters", "botocore", "boto3", "composition"},
        )
