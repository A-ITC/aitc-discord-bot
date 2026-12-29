"""Manual draws use delivery without passing reply credentials into the domain."""

from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass
from domain.services.command_validation import (
    option_names,
    selected_source,
    source_guild,
)
from domain.value_objects.command import CommandArguments
from ports.work_delivery import WorkDelivery

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any
    from domain.value_objects.command import CommandContext
    from ports.execution import CommandExecution


@dataclass
class GatchaDrawStrategy:
    delivery: WorkDelivery
    source: object
    posting = True

    def validate(self, options: Mapping[str, Any], context: CommandContext):
        """コマンドの引数と実行条件を検証する。"""
        option_names(options, optional={"server"})
        selected_source(options)
        return CommandArguments(source_guild_id=source_guild(self.source))

    def execute(
        self,
        arguments: CommandArguments,
        context: CommandContext,
        execution: CommandExecution,
    ):
        """検証済みの入力に従って処理を実行する。"""
        self.delivery.deliver(
            {
                "id": context.job_id,
                "guild_id": context.guild_id,
                "channel_id": context.channel_id,
                "timestamp": context.timestamp,
                "created_at": context.created_at,
                "deadline": context.deadline,
                "source_guild_id": arguments.source_guild_id,
                "action": {
                    "command": "gatcha",
                    "sub_command": "draw",
                },
            },
            execution,
        )
