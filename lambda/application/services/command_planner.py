"""Connect a selected domain strategy to execution, keeping tokens in application."""

from __future__ import annotations
from typing import TYPE_CHECKING

from application.dto.command_execution_dto import ExecutionPlan
from application.mappers.history_identity_mapper import execution_job
from application.dto.reply_target import reply_target
from domain.value_objects.announcement_type import SCHEDULED_POST
from domain.value_objects.command import Command, CommandActor, CommandContext

if TYPE_CHECKING:
    from collections.abc import Callable
    from application.dto.command_request import ReplyTarget
    from application.dto.command_execution_dto import (
        CommandContext as ApplicationCommandContext,
        ExecutionJob,
        ScheduledMessageBody,
    )
    from domain.strategies.command_dispatcher import CommandDispatcher


class CommandPlanner:
    def __init__(
        self, dispatcher_for: Callable[[ReplyTarget | None], CommandDispatcher]
    ) -> None:
        """処理に必要な依存関係と設定を保持する。"""
        self.dispatcher_for = dispatcher_for

    def execute(self, request: ApplicationCommandContext) -> ExecutionPlan:
        """検証済みの入力に従って処理を実行する。"""
        job = execution_job(request.message, request.action)
        return self._plan(
            job,
            request.command,
            target=reply_target(job),
            roles=tuple(request.message.get("roles", ())),
            message_menu=request.message_menu,
            actor=request.actor,
        )

    def scheduled_post(self, job: ScheduledMessageBody) -> ExecutionPlan:
        """Schedulerの投稿を同じコマンドとして振り分ける。"""
        return self._plan(
            job,
            Command(SCHEDULED_POST, job["args"]),
            target=None,
            automatic=True,
        )

    def _plan(
        self,
        job: ExecutionJob | ScheduledMessageBody,
        command: Command,
        *,
        target: ReplyTarget | None,
        roles: tuple[str, ...] = (),
        message_menu: bool = False,
        automatic: bool = False,
        actor: CommandActor | None = None,
    ) -> ExecutionPlan:
        """各入口の入力を共通のStrategyへ渡し、実行計画を作る。"""
        context = CommandContext(
            job_id=job["id"],
            guild_id=job["guild_id"],
            channel_id=job["channel_id"],
            timestamp=job["timestamp"],
            created_at=job["created_at"],
            deadline=job["deadline"],
            roles=roles,
            message_menu=message_menu,
            scheduled=automatic,
            actor=actor,
        )
        strategy = self.dispatcher_for(target).select(command.name)
        arguments = strategy.validate(command.options, context)
        job = {
            **job,
            "args": dict(arguments.values),
        }
        if arguments.source_guild_id is not None:
            job["source_guild_id"] = arguments.source_guild_id
        return ExecutionPlan(
            job,
            lambda execution: strategy.execute(arguments, context, execution),
            posting=strategy.posting,
            automatic=automatic,
        )
