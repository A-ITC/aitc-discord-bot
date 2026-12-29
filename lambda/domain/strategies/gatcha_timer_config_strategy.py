"""Validate timer options and replace the destination's weekly slot."""

from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass
from domain.value_objects.discord_id import DiscordId
from domain.services.command_validation import (
    destination_guild,
    option_names,
    require_applied,
    selected_source,
    source_guild,
    text_channel,
)
from domain.services.management_authorization import require_management
from domain.services.gatcha_rules import schedule
from domain.value_objects.command import CommandArguments
from ports.gatcha import TimerStore, WorkReader

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any
    from domain.value_objects.command import CommandContext
    from ports.execution import CommandExecution


@dataclass
class GatchaTimerConfigStrategy:
    timers: TimerStore
    reader: WorkReader
    source: object
    guild_ids: frozenset[str]
    posting = False

    def validate(self, options: Mapping[str, Any], context: CommandContext):
        """コマンドの引数と実行条件を検証する。"""
        option_names(
            options,
            {
                "guild",
                "channel",
                "day",
                "hour",
            },
            {"server"},
        )
        source = source_guild(self.source)
        require_management(
            guild_id=context.guild_id,
            roles=context.roles,
            management_guild_id=source,
        )
        selected_source(options)
        return CommandArguments(
            {
                "guild": destination_guild(options["guild"], self.guild_ids),
                "channel": DiscordId(options["channel"]).value,
                "slots": schedule(options["day"], options["hour"]),
            },
            source,
        )

    def execute(
        self,
        arguments: CommandArguments,
        context: CommandContext,
        execution: CommandExecution,
    ):
        """検証済みの入力に従って処理を実行する。"""
        args = arguments.values
        text_channel(self.reader, args["channel"], args["guild"])
        require_applied(
            self.timers.save(
                args["guild"],
                channel_id=args["channel"],
                source_guild_id=arguments.source_guild_id,
                slots=args["slots"],
                revision=context.job_id,
            )
        )
        return "投稿先チャンネルと曜日・時刻を置き換えました（JST、週1枠）。"
