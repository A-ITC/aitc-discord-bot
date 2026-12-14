"""UseCase boundaries, receipt ordering, execution recovery and scheduled jobs."""
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock

LAMBDA = Path(__file__).resolve().parents[1] / "lambda"
sys.path.insert(0, str(LAMBDA))

from application.dto.command_intake_dto import CommandIntakeInput
from application.dto.command_worker_dto import CommandWorkerInput, ExecutionPlan
from adapters.inbound.discord.command_mapper import to_command
from adapters.inbound.discord.history import message_identity
from domain.value_objects.command_action import CommandAction
from domain.value_objects.command import Command
from application.dto.gatcha_scheduler_dto import GatchaSchedulerInput
from application.errors import InvalidCommand, Retryable, UnknownDelivery, UnsupportedCommand
from application.mappers.history_identity_mapper import execution_job, history_identity
from application.usecases.command_intake_usecase import CommandIntakeUseCase
from application.usecases.command_worker_usecase import CommandWorkerUseCase
from application.usecases.gatcha_scheduler_usecase import GatchaSchedulerUseCase
from domain.entities.gatcha_history import GatchaHistory
from domain.value_objects.history_status import HistoryStatus as Status
from domain.value_objects.schedule_slot import ScheduleSlot
from domain.entities.timer import Timer

NOW = 1_000_000
GUILD = "222222222222222222"
CHANNEL = "333333333333333333"


def message(name="ping", options=None):
    return {"kind": "command", "id": "777777777777777777",
            "timestamp": NOW * 1000, "guild_id": GUILD, "channel_id": CHANNEL,
            "application_id": "111111111111111111", "token": "private-token",
            "roles": [], "created_at": NOW, "deadline": NOW + 300,
            "data": {"type": 1, "name": name, "options": options or {}}}


class MemoryExecution:
    """Keep state between deliveries without a concrete repository or transport."""

    def __init__(self, job, *, status=Status.QUEUED, events=None):
        self.identity = history_identity(job)
        self.events = events if events is not None else []
        self.busy = False
        self.record = GatchaHistory(job_id=job["id"], timestamp=job["timestamp"],
            guild_id=job["guild_id"], channel_id=job["channel_id"], status=status,
            source_guild_id=job.get("source_guild_id"), mode="MANUAL")

    def read(self):
        return self.record

    def claim(self, now):
        if self.busy:
            return None
        self.events.append("claim")
        self.record = replace(self.record, status=Status.RUNNING, lease_until=now + 60)
        return self.record

    def begin_notification(self, text, status, *, result):
        self.record = replace(self.record, status=Status.NOTIFYING, notification_text=text,
                              completion_status=status, result=result)

    def retry(self):
        self.record = replace(self.record, status=Status.RETRY)

    def unknown(self, reason):
        self.record = replace(self.record, status=Status.UNKNOWN, result=reason)

    def expire(self):
        self.record = replace(self.record, status=Status.EXPIRED)

    def complete_delivery(self):
        self.record = replace(self.record, status=Status.SUCCESS, result="completed")

    def fail_automatic(self, result="not_delivered"):
        self.record = replace(self.record, status=Status.FAILED, result=result)


class CommandIntakeUseCaseTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.history, self.queue, self.responder = Mock(), Mock(), Mock()
        self.responder.acknowledge.side_effect = lambda *_: self.events.append("ack") or True
        self.history.receive.side_effect = lambda *_: self.events.append("receive")
        self.queue.enqueue.side_effect = lambda *_: self.events.append("enqueue")
        self.factory = Mock(side_effect=lambda: self.events.append("history") or self.history)
        self.usecase = CommandIntakeUseCase(history=self.factory, queue=self.queue, responder=self.responder)
        self.request = CommandIntakeInput(message(), message_identity(message()), public_reply=True)

    def execute_with_failure(self):
        with self.assertLogs("application.usecases.command_intake_usecase", "ERROR"):
            return self.usecase.execute(self.request)

    def test_acknowledges_before_resolving_history_and_queueing(self):
        output = self.usecase.execute(self.request)
        self.assertEqual(self.events, ["ack", "history", "receive", "enqueue"])
        self.assertEqual(output.status, "queued")
        self.assertTrue(output.newly_acknowledged)
        self.queue.enqueue.assert_called_once_with(self.request.message)
        self.assertEqual(self.responder.acknowledge.call_args.args[1], {"type": 5})
        identity = self.history.receive.call_args.args[0]
        self.assertFalse(hasattr(identity, "token"))
        self.assertNotIn("private-token", repr(identity))

    def test_callback_failure_never_accesses_history_or_queue(self):
        self.responder.acknowledge.side_effect = Retryable("callback")
        with self.assertRaises(Retryable):
            self.usecase.execute(self.request)
        self.factory.assert_not_called()
        self.queue.enqueue.assert_not_called()

    def test_non_public_receipt_keeps_the_original_response_private(self):
        self.usecase.execute(replace(self.request, public_reply=False))
        self.assertEqual(self.responder.acknowledge.call_args.args[1],
                         {"type": 5, "data": {"flags": 64}})

    def test_history_failure_is_reported_after_acknowledgement(self):
        self.factory.side_effect = RuntimeError("storage")
        output = self.execute_with_failure()
        self.assertEqual(output.status, "receipt_failed")
        self.queue.enqueue.assert_not_called()
        self.responder.reply.assert_called_once()
        self.assertEqual(self.events, ["ack"])

    def test_failed_receipt_records_non_retryable_intake_failure(self):
        self.history.receive.side_effect = RuntimeError("storage")
        self.history.record_intake_failure.return_value = True
        self.assertEqual(self.execute_with_failure().status, "receipt_failed")
        self.assertFalse(self.history.record_intake_failure.call_args.kwargs["retry"])
        self.queue.enqueue.assert_not_called()

    def test_unknown_enqueue_result_does_not_overwrite_worker_outcome(self):
        self.queue.enqueue.side_effect = RuntimeError("accepted but response lost")
        self.history.record_intake_failure.return_value = False
        output = self.execute_with_failure()
        self.assertEqual(output.status, "enqueue_unknown")
        self.assertTrue(self.history.record_intake_failure.call_args.kwargs["retry"])
        self.responder.reply.assert_not_called()

    def test_duplicate_callback_never_replaces_existing_response_on_intake_failure(self):
        self.responder.acknowledge.side_effect = None
        self.responder.acknowledge.return_value = False
        self.queue.enqueue.side_effect = RuntimeError("queue")
        self.history.record_intake_failure.return_value = True
        output = self.execute_with_failure()
        self.assertFalse(output.newly_acknowledged)
        self.responder.reply.assert_not_called()

    def test_dto_repr_omits_credentials_while_logs_include_exception_details(self):
        self.queue.enqueue.side_effect = RuntimeError("private-token")
        self.history.record_intake_failure.return_value = True
        with self.assertLogs("application.usecases.command_intake_usecase", "ERROR") as logs:
            output = self.usecase.execute(self.request)
        self.assertNotIn("private-token", repr(self.request) + repr(output))
        self.assertIn("RuntimeError: private-token", str(logs.output))
        self.assertIsNotNone(logs.records[0].exc_info)
        with self.assertRaises(FrozenInstanceError):
            output.status = "queued"


class CommandWorkerUseCaseTests(unittest.TestCase):
    def setUp(self):
        self.message = message()
        self.job = execution_job(self.message, CommandAction("ping", ""))
        self.events = []
        self.execution = MemoryExecution(self.job, events=self.events)
        self.operation = Mock(side_effect=lambda _: self.events.append("operation") or "Pong!")
        self.dispatcher = Mock()
        self.dispatcher.execute.return_value = ExecutionPlan(self.job, self.operation)
        self.notifier = Mock()
        self.notifier.send.side_effect = self.notify
        self.delivery, self.history = Mock(), Mock()
        self.execution_for = Mock(return_value=self.execution)
        self.usecase = CommandWorkerUseCase(execution_for=self.execution_for,
            delivery=self.delivery, dispatcher=self.dispatcher, notifier=self.notifier,
            command_history=self.history, clock=lambda: NOW)

    def notify(self, job, execution):
        self.events.append("notify")
        execution.record = replace(execution.record, status=execution.record.completion_status)

    def execute(self, job=None):
        value = self.message if job is None else job
        command = to_command(value['data']) if value.get('kind') == 'command' else None
        action = CommandAction("ping", "") if command is not None else None
        return self.usecase.execute(CommandWorkerInput(value, command, action=action))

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
        for error, result in ((InvalidCommand("引数が不正です。"), "invalid_command"),
                              (UnsupportedCommand("利用できません。"), "unsupported_command")):
            with self.subTest(result=result):
                self.setUp()
                self.dispatcher.execute.side_effect = error
                self.execute()
                self.assertIs(self.execution.record.status, Status.FAILED)
                self.assertEqual(self.execution.record.result, result)
                self.operation.assert_not_called()
                self.history.update_pending.assert_not_called()

    def test_expired_command_notifies_without_running(self):
        self.usecase.clock = lambda: NOW + 301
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
            self.execution.record = replace(self.execution.record, status=Status.SENDING)
            raise UnknownDelivery("response lost")
        self.operation.side_effect = unknown
        self.dispatcher.execute.return_value = ExecutionPlan(self.job, self.operation, posting=True)
        with self.assertLogs("application.usecases.command_worker_usecase", "ERROR"):
            self.execute()
        self.assertIs(self.execution.record.status, Status.UNKNOWN)
        self.notifier.send.assert_not_called()
        self.execute()
        self.operation.assert_called_once()

    def test_interrupted_send_is_not_reexecuted_after_lease_expiry(self):
        self.execution.record = replace(self.execution.record, status=Status.SENDING, lease_until=NOW - 1)
        self.execute()
        self.assertIs(self.execution.record.status, Status.UNKNOWN)
        self.operation.assert_not_called()

    def test_manual_delivery_completes_without_link_notification_and_updates_command_history(self):
        self.job.update(action={"command": "gatcha", "sub_command": "draw"}, source_guild_id=GUILD)
        self.execution = MemoryExecution(self.job)
        self.execution_for.return_value = self.execution
        def delivered(_):
            self.execution.record = replace(self.execution.record, status=Status.DELIVERED,
                                            posted_message_id="666666666666666666")
        self.operation.side_effect = delivered
        self.dispatcher.execute.return_value = ExecutionPlan(self.job, self.operation, posting=True)
        self.execute()
        self.assertIs(self.execution.record.status, Status.SUCCESS)
        self.assertIsNone(self.execution.record.notification_text)
        self.notifier.send.assert_not_called()
        self.history.update_pending.assert_called_once()
        self.assertTrue(self.history.update_pending.call_args.kwargs["after_delivery"])

    def test_group_command_uses_only_the_current_message_and_flat_command(self):
        self.message['data'] = {'type': 1, 'name': 'gatcha channel add', 'options': {}}
        self.execute()
        context = self.dispatcher.execute.call_args.args[0]
        self.assertFalse(hasattr(context, 'legacy_job'))
        self.assertEqual(context.command, Command("gatcha channel add", {}))

    def test_scheduled_job_uses_delivery_without_dispatch_or_private_notification(self):
        job = {"kind": "scheduled", "id": "scheduled", "timestamp": NOW * 1000,
               "created_at": NOW, "deadline": NOW + 300, "guild_id": GUILD,
               "channel_id": CHANNEL, "source_guild_id": GUILD,
               "action": {"command": "gatcha", "sub_command": "auto"}, "timer_version": "v1"}
        self.execution = MemoryExecution(job)
        self.execution_for.return_value = self.execution
        def delivered(*_):
            self.execution.record = replace(self.execution.record, status=Status.DELIVERED)
        self.delivery.deliver.side_effect = delivered
        self.execute(job)
        self.delivery.deliver.assert_called_once_with(job, self.execution)
        self.dispatcher.execute.assert_not_called()
        self.notifier.send.assert_not_called()
        self.assertIs(self.execution.record.status, Status.SUCCESS)


class GatchaSchedulerUseCaseTests(unittest.TestCase):
    def setUp(self):
        self.stamp = datetime(2026, 12, 7, 0, tzinfo=timezone.utc)  # Monday 09:00 JST.
        self.now = self.stamp.timestamp()
        self.timer = Timer(guild_id=GUILD, active=True, version="v1", channel_id=CHANNEL,
                           source_guild_id=GUILD, slots=(ScheduleSlot(day=0, hour=9),))
        self.timers, self.queue = Mock(), Mock()
        self.timers.list_active.return_value = [self.timer]
        self.usecase = GatchaSchedulerUseCase(timers=self.timers, queue=self.queue,
            guild_ids=frozenset({GUILD}), clock=lambda: self.now)

    def execute(self):
        return self.usecase.execute(GatchaSchedulerInput(self.stamp))

    def test_only_allowed_active_timers_for_jst_slot_are_queued(self):
        self.timers.list_active.return_value += [replace(self.timer, guild_id="other"),
            replace(self.timer, active=False), replace(self.timer, slots=(ScheduleSlot(day=0, hour=10),))]
        output = self.execute()
        self.assertEqual(output.queued, 1)
        job = self.queue.enqueue.call_args.args[0]
        self.assertEqual((job["kind"], job["timer_version"]), ("scheduled", "v1"))
        self.assertNotIn("version", job)
        self.assertEqual(job["timestamp"], int(self.now) * 1000)
        self.assertEqual(job["deadline"], int(self.now) + 300)
        self.assertNotIn("token", job)
        self.assertNotIn("application_id", job)

    def test_same_event_generates_same_job_id(self):
        self.execute()
        first = self.queue.enqueue.call_args.args[0]["id"]
        self.execute()
        self.assertEqual(self.queue.enqueue.call_args.args[0]["id"], first)
        self.assertEqual(len(first), 24)

    def test_outside_window_never_reads_timers_or_queues(self):
        for offset in (-1, 301):
            with self.subTest(offset=offset):
                self.now = self.stamp.timestamp() + offset
                output = self.execute()
                self.assertEqual((output.queued, output.result), (0, "outside_window"))
        self.timers.list_active.assert_not_called()
        self.queue.enqueue.assert_not_called()

    def test_last_second_of_window_is_included(self):
        self.now += 300
        self.assertEqual(self.execute().queued, 1)

    def test_queue_failure_propagates_for_retry(self):
        self.queue.enqueue.side_effect = Retryable("queue")
        with self.assertRaises(Retryable):
            self.execute()

    def test_rejects_naive_or_non_hourly_input(self):
        for stamp in (self.stamp.replace(tzinfo=None), self.stamp.replace(minute=1),
                      self.stamp.replace(second=1), self.stamp.replace(microsecond=1)):
            with self.subTest(stamp=stamp), self.assertRaises(ValueError):
                GatchaSchedulerInput(stamp)


class UseCaseDependencyTests(unittest.TestCase):
    def test_imports_without_aws_discord_adapters_or_environment_configuration(self):
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from dataclasses import asdict; "
            "from application.dto.discord_ping_dto import DiscordPingInput; "
            "from application.usecases.discord_ping_usecase import DiscordPingUseCase; "
            "from application.usecases.command_intake_usecase import CommandIntakeUseCase; "
            "from application.usecases.command_worker_usecase import CommandWorkerUseCase; "
            "from application.usecases.gatcha_scheduler_usecase import GatchaSchedulerUseCase; "
            "assert asdict(DiscordPingUseCase().execute(DiscordPingInput())) == {'type': 1}; "
            "assert not any(name.split('.')[0] in "
            "{'boto3', 'botocore', 'cryptography', 'adapters', 'discord_bot', 'composition'} "
            "for name in sys.modules)"
        )
        subprocess.run([sys.executable, "-c", code, str(LAMBDA)], check=True, capture_output=True, text=True)


if __name__ == "__main__":
    unittest.main()
