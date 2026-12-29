"""タイマーに基づくコマンドの定時投入を検証する。"""

from dataclasses import replace
from domain.errors import InvalidCommand, Retryable
from domain.value_objects.schedule_slot import ScheduleSlot
from tests.support.application_usecases import CommandSchedulerUseCaseFixture
from datetime import datetime, timezone
from unittest.mock import Mock
from application.dto.command_scheduler_usecase_dto import CommandSchedulerUseCaseInput
from application.usecases.command_scheduler_usecase import CommandSchedulerUseCase
from application.messages.scheduled_message import ScheduledMessage
from domain.entities.timer import Timer
from tests.support.gatcha import SOURCE, DEST, CHANNEL
from tests.support.diagnostics import RecoveryLoggingFixture
import subprocess
import sys
import unittest
from tests.support.paths import LAMBDA
from tests.support.dependency_rules import assert_inward_dependencies


class CommandSchedulerUseCaseTests(CommandSchedulerUseCaseFixture):
    def test_rejects_naive_or_non_hourly_input_before_reading_timers(self):
        """時差情報のない日時や正時以外の日時を処理開始前に拒否する。"""
        for value in (
            self.stamp.replace(tzinfo=None),
            self.stamp.replace(minute=1),
            self.stamp.replace(second=1),
            self.stamp.replace(microsecond=1),
        ):
            with self.subTest(stamp=value):
                request = CommandSchedulerUseCaseInput(value)
                with self.assertRaisesRegex(
                    InvalidCommand, "Expected an hourly scheduled_time"
                ):
                    self.usecase.execute(request)
        self.timers.list_active.assert_not_called()
        self.queue.enqueue.assert_not_called()

    def test_only_allowed_active_timers_for_jst_slot_are_queued(self):
        self.timers.list_active.return_value += [
            replace(self.timer, guild_id="other"),
            replace(self.timer, active=False),
            replace(self.timer, slots=(ScheduleSlot(day=0, hour=10),)),
        ]
        output = self.execute()
        self.assertEqual(output.queued, 1)
        message = self.queue.enqueue.call_args.args[0]
        self.assertIsInstance(message, ScheduledMessage)
        job = message.to_mapping()
        self.assertEqual((job["kind"], job["timer_version"]), ("scheduled", "v1"))
        self.assertNotIn("version", job)
        self.assertEqual(job["timestamp"], int(self.now) * 1000)
        self.assertEqual(job["deadline"], int(self.now) + 300)
        self.assertNotIn("token", job)
        self.assertNotIn("application_id", job)

    def test_same_event_generates_same_job_id(self):
        self.execute()
        first = self.queue.enqueue.call_args.args[0].id
        self.execute()
        self.assertEqual(self.queue.enqueue.call_args.args[0].id, first)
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


class RecoveryLoggingTests(RecoveryLoggingFixture):
    def test_scheduler_partial_failure_logs_completed_count_and_reraises(self):
        stamp = datetime(2026, 12, 7, tzinfo=timezone.utc)
        timer = Timer(
            guild_id=SOURCE,
            active=True,
            version="v1",
            channel_id=CHANNEL,
            source_guild_id=SOURCE,
            slots=(ScheduleSlot(day=0, hour=9),),
        )
        timers, queue = Mock(), Mock()
        timers.list_active.return_value = [timer, replace(timer, guild_id=DEST)]
        error = RuntimeError("example enqueue failure")
        queue.enqueue.side_effect = [None, error]
        service = CommandSchedulerUseCase(
            timers=timers,
            queue=queue,
            guild_ids=frozenset({SOURCE, DEST}),
            clock=lambda: stamp.timestamp(),
        )
        with (
            self.assertLogs(level="ERROR") as captured,
            self.assertRaises(RuntimeError) as caught,
        ):
            service.execute(CommandSchedulerUseCaseInput(stamp))
        self.assertIs(caught.exception, error)
        self.assertEqual(captured.records[0].queued_count, 1)
        self.assertIn("example enqueue failure", captured.output[0])
        self.assertNotIn("job_id", vars(captured.records[0]))


class UseCaseDependencyTests(unittest.TestCase):
    def test_imports_without_aws_discord_adapters_or_environment_configuration(self):
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from application.usecases.command_scheduler_usecase import CommandSchedulerUseCase; "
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
            "application/usecases/command_scheduler_usecase.py",
            {"adapters", "botocore", "boto3", "composition"},
        )
