"""Validate and disable the invoking channel as a work source."""
from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass
from ports.identifier_validator import IdentifierValidator
from domain.services.command_validation import option_names, source_guild
from domain.services.management_authorization import require_management
from domain.services.source_channel_service import set_source_channel_active
from domain.value_objects.command import CommandArguments
from ports.gatcha import SourceStore, WorkReader

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any
    from domain.value_objects.command import CommandContext
    from ports.execution import CommandExecution

@dataclass
class GatchaChannelRemoveStrategy:
    sources: SourceStore
    reader: WorkReader
    source: object
    identifiers: IdentifierValidator
    posting = False

    def validate(self, options: Mapping[str, Any], context: CommandContext):
        """コマンドの引数と実行条件を検証する。"""
        option_names(options)
        source = source_guild(self.source, self.identifiers)
        require_management(
            guild_id=context.guild_id,
            roles=context.roles,
            management_guild_id=source,
        )
        return CommandArguments(source_guild_id=source)

    def execute(self, arguments: CommandArguments, context: CommandContext, execution: CommandExecution):
        """検証済みの入力に従って処理を実行する。"""
        set_source_channel_active(
            sources=self.sources,
            reader=self.reader,
            source_guild_id=arguments.source_guild_id,
            channel_id=context.channel_id,
            active=False,
            revision=context.job_id,
        )
        return "このチャンネルの作品を抽選対象から外しました。"
