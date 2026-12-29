"""Shared fixtures for application usecases tests."""

from dataclasses import replace
from datetime import datetime, timezone
import unittest
from unittest.mock import Mock
from application.dto.command_request import CommandRequest
from application.dto.discord_slash_command_usecase_dto import (
    DiscordSlashCommandUseCaseInput,
)
from application.dto.command_execution_dto import CommandExecutionInput, ExecutionPlan
from adapters.inbound.discord.command_mapper import to_command
from adapters.inbound.discord.history import message_identity
from domain.value_objects.command_action import CommandAction
from application.dto.command_scheduler_usecase_dto import CommandSchedulerUseCaseInput
from application.mappers.history_identity_mapper import execution_job, history_identity
from application.usecases.discord_slash_command_usecase import (
    DiscordSlashCommandUseCase,
)
from application.services.command_executor import CommandExecutor
from application.usecases.command_scheduler_usecase import CommandSchedulerUseCase
from domain.entities.gatcha_history import GatchaHistory
from domain.value_objects.history_status import HistoryStatus as Status
from domain.value_objects.schedule_slot import ScheduleSlot
from domain.entities.timer import Timer


NOW = 1_000_000


GUILD = "222222222222222222"


CHANNEL = "333333333333333333"


def message(name="ping", options=None):
    return {
        "kind": "command",
        "id": "777777777777777777",
        "timestamp": NOW * 1000,
        "guild_id": GUILD,
        "channel_id": CHANNEL,
        "application_id": "111111111111111111",
        "token": "private-token",
        "roles": [],
        "created_at": NOW,
        "deadline": NOW + 300,
        "data": {"type": 1, "name": name, "options": options or {}},
    }


class MemoryExecution:
    """Keep state between deliveries without a concrete repository or transport."""

    def __init__(self, job, *, status=Status.QUEUED, events=None):
        self.identity = history_identity(job)
        self.events = events if events is not None else []
        self.busy = False
        self.record = GatchaHistory(
            job_id=job["id"],
            timestamp=job["timestamp"],
            guild_id=job["guild_id"],
            channel_id=job["channel_id"],
            status=status,
            source_guild_id=job.get("source_guild_id"),
            mode="MANUAL",
        )

    def read(self):
        return self.record

    def claim(self, now):
        if self.busy:
            return None
        self.events.append("claim")
        self.record = replace(self.record, status=Status.RUNNING, lease_until=now + 60)
        return self.record

    def begin_notification(self, text, status, *, result):
        self.record = replace(
            self.record,
            status=Status.NOTIFYING,
            notification_text=text,
            completion_status=status,
            result=result,
        )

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


class DiscordSlashCommandUseCaseFixture(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.history, self.service, self.responder = Mock(), Mock(), Mock()
        self.responder.acknowledge.side_effect = lambda *_: (
            self.events.append("ack") or True
        )
        self.history.receive.side_effect = lambda *_: self.events.append("receive")
        self.service.execute.side_effect = lambda *_, **__: self.events.append(
            "execute"
        )
        self.factory = Mock(
            side_effect=lambda: self.events.append("history") or self.history
        )
        self.usecase = DiscordSlashCommandUseCase(
            history=self.factory,
            executor=lambda: self.service,
            responder=self.responder,
            sleep=lambda _: None,
        )
        self.request = DiscordSlashCommandUseCaseInput(
            CommandRequest(
                message(),
                message_identity(message()),
                public_reply=True,
                command=CommandExecutionInput(
                    message(),
                    to_command(message()["data"]),
                    action=CommandAction("ping", ""),
                ),
            )
        )

    def execute_with_failure(self):
        with self.assertLogs(
            "application.usecases.discord_slash_command_usecase", "ERROR"
        ):
            return self.usecase.execute(self.request)


class CommandExecutorFixture(unittest.TestCase):
    def setUp(self):
        self.message = message()
        self.job = execution_job(self.message, CommandAction("ping", ""))
        self.events = []
        self.execution = MemoryExecution(self.job, events=self.events)
        self.operation = Mock(
            side_effect=lambda _: self.events.append("operation") or "Pong!"
        )
        self.dispatcher = Mock()
        self.dispatcher.execute.return_value = ExecutionPlan(self.job, self.operation)
        self.notifier = Mock()
        self.notifier.send.side_effect = self.notify
        self.delivery, self.history = Mock(), Mock()
        self.execution_for = Mock(return_value=self.execution)
        self.usecase = CommandExecutor(
            execution_for=self.execution_for,
            delivery=self.delivery,
            dispatcher=self.dispatcher,
            notifier=self.notifier,
            command_history=self.history,
            clock=lambda: NOW,
        )

    def notify(self, job, execution):
        self.events.append("notify")
        execution.record = replace(
            execution.record, status=execution.record.completion_status
        )

    def execute(self, job=None):
        value = self.message if job is None else job
        command = to_command(value["data"]) if value.get("kind") == "command" else None
        action = CommandAction("ping", "") if command is not None else None
        return self.usecase.execute(
            CommandExecutionInput(value, command, action=action)
        )


class CommandSchedulerUseCaseFixture(unittest.TestCase):
    def setUp(self):
        self.stamp = datetime(2026, 12, 7, 0, tzinfo=timezone.utc)  # Monday 09:00 JST.
        self.now = self.stamp.timestamp()
        self.timer = Timer(
            guild_id=GUILD,
            active=True,
            version="v1",
            channel_id=CHANNEL,
            source_guild_id=GUILD,
            slots=(ScheduleSlot(day=0, hour=9),),
        )
        self.timers, self.queue = Mock(), Mock()
        self.timers.list_active.return_value = [self.timer]
        self.usecase = CommandSchedulerUseCase(
            timers=self.timers,
            queue=self.queue,
            guild_ids=frozenset({GUILD}),
            clock=lambda: self.now,
        )

    def execute(self):
        return self.usecase.execute(CommandSchedulerUseCaseInput(self.stamp))
