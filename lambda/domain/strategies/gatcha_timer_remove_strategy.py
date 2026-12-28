"""Validate the destination and stop automatic posting."""
from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass
from ports.identifier_validator import IdentifierValidator
from domain.services.command_validation import destination_guild, option_names, require_applied, source_guild
from domain.services.management_authorization import require_management
from domain.value_objects.command import CommandArguments
from ports.gatcha import TimerStore

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any
    from domain.value_objects.command import CommandContext
    from ports.execution import CommandExecution

@dataclass
class GatchaTimerRemoveStrategy:
    timers: TimerStore
    source: object
    guild_ids: frozenset[str]
    identifiers: IdentifierValidator
    posting = False

    def validate(self, options: Mapping[str, Any], context: CommandContext):
        """コマンドの引数と実行条件を検証する。"""
        option_names(options, {"guild"})
        source = source_guild(self.source, self.identifiers)
        require_management(
            guild_id=context.guild_id,
            roles=context.roles,
            management_guild_id=source,
        )
        return CommandArguments({"guild": destination_guild(options["guild"], self.guild_ids, self.identifiers)}, source)

    def execute(self, arguments: CommandArguments, context: CommandContext, execution: CommandExecution):
        """検証済みの入力に従って処理を実行する。"""
        require_applied(self.timers.stop(arguments.values["guild"], revision=context.job_id))
        return "このサーバーの自動投稿を停止しました。"
