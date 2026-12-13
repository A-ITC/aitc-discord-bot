"""Validate the destination and stop automatic posting."""
from dataclasses import dataclass
from ports.identifier_validator import IdentifierValidator
from domain.services.command_validation import destination_guild, management, option_names, require_applied, source_guild
from domain.value_objects.command import CommandArguments
from ports.gatcha import TimerStore

@dataclass
class GatchaTimerRemoveStrategy:
    timers: TimerStore
    source: object
    guild_ids: frozenset[str]
    identifiers: IdentifierValidator
    posting = False

    def validate(self, options, context):
        option_names(options, {"guild"})
        source = source_guild(self.source, self.identifiers)
        management(context, source)
        return CommandArguments({"guild": destination_guild(options["guild"], self.guild_ids, self.identifiers)}, source)

    def execute(self, arguments, context, execution):
        require_applied(self.timers.stop(arguments.values["guild"], revision=context.job_id))
        return "このサーバーの自動投稿を停止しました。"
