"""Disable a selected work without depending on another strategy."""
from dataclasses import dataclass
from ports.identifier_validator import IdentifierValidator
from domain.errors import InvalidCommand
from domain.services.command_validation import management, message_target, require_applied, source_guild, text_channel
from domain.value_objects.command import CommandArguments
from ports.gatcha import WorkStore, WorkReader

@dataclass
class GatchaRemoveStrategy:
    works: WorkStore
    reader: WorkReader
    source: object
    identifiers: IdentifierValidator
    posting = False

    def validate(self, options, context):
        source = source_guild(self.source, self.identifiers)
        management(context, source)
        return CommandArguments({"message_id": message_target(options, context, self.identifiers)}, source)

    def execute(self, arguments, context, execution):
        source, channel = arguments.source_guild_id, context.channel_id
        message_id = arguments.values["message_id"]
        text_channel(self.reader, channel, source)
        work = self.works.find_by_id(source, channel, message_id)
        if work is not None and work.channel_id != channel:
            raise InvalidCommand("対象メッセージが一致しません。")
        require_applied(self.works.save(source, channel, message_id, active=False, revision=context.job_id))
        return "作品を抽選対象から外しました。"
