"""Register a selected message through repository and reader ports."""
from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass
from ports.identifier_validator import IdentifierValidator
from domain.services.command_validation import message_target, source_guild
from domain.services.management_authorization import require_management
from domain.services.work_registration_service import register_work
from domain.value_objects.command import CommandArguments
from ports.gatcha import SourceStore, WorkStore, WorkReader

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any
    from domain.value_objects.command import CommandContext
    from ports.execution import CommandExecution

@dataclass
class GatchaRegisterStrategy:
    sources: SourceStore
    works: WorkStore
    reader: WorkReader
    source: object
    identifiers: IdentifierValidator
    posting = False

    def validate(self, options: Mapping[str, Any], context: CommandContext):
        """コマンドの引数と実行条件を検証する。"""
        source = source_guild(self.source, self.identifiers)
        require_management(
            guild_id=context.guild_id,
            roles=context.roles,
            management_guild_id=source,
        )
        return CommandArguments({
            "message_id": message_target(options, context, self.identifiers),
        }, source)

    def execute(self, arguments: CommandArguments, context: CommandContext, execution: CommandExecution):
        """検証済みの入力に従って処理を実行する。"""
        register_work(
            sources=self.sources,
            works=self.works,
            reader=self.reader,
            source_guild_id=arguments.source_guild_id,
            channel_id=context.channel_id,
            message_id=arguments.values["message_id"],
            revision=context.job_id,
        )
        return "作品を手動抽選・自動投稿の対象として登録しました。"
