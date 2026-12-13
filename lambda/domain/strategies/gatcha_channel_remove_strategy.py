"""Validate and disable the invoking channel as a work source."""
from dataclasses import dataclass
from ports.identifier_validator import IdentifierValidator
from domain.services.command_validation import management, option_names, require_applied, source_guild, text_channel
from domain.value_objects.command import CommandArguments
from ports.gatcha import SourceStore, WorkReader

@dataclass
class GatchaChannelRemoveStrategy:
    sources: SourceStore
    reader: WorkReader
    source: object
    identifiers: IdentifierValidator
    posting = False

    def validate(self, options, context):
        option_names(options)
        source = source_guild(self.source, self.identifiers)
        management(context, source)
        return CommandArguments(source_guild_id=source)

    def execute(self, arguments, context, execution):
        source = arguments.source_guild_id
        text_channel(self.reader, context.channel_id, source)
        require_applied(self.sources.save(source, context.channel_id, active=False, revision=context.job_id))
        return "このチャンネルの作品を抽選対象から外しました。"
