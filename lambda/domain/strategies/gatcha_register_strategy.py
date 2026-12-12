"""Register a selected message through repository and reader ports."""
from dataclasses import dataclass
from domain.errors import InvalidCommand
from domain.services.command_validation import management, message_target, require_applied, source_guild, text_channel
from domain.value_objects.command import CommandArguments
from ports.gatcha import SourceStore, WorkStore, WorkReader

@dataclass
class GatchaRegisterStrategy:
    sources: SourceStore
    works: WorkStore
    reader: WorkReader
    source: object
    posting = False

    def validate(self, options, context):
        source = source_guild(self.source)
        management(context, source)
        return CommandArguments({"message_id": message_target(options, context)}, source)

    def execute(self, arguments, context, execution):
        source, channel = arguments.source_guild_id, context.channel_id
        message_id = arguments.values["message_id"]
        text_channel(self.reader, channel, source)
        entry = self.sources.find_by_id(source, channel)
        if entry is None or not entry.active:
            raise InvalidCommand("先に gatcha channel add でこのチャンネルを登録してください。")
        message = self.reader.message(channel, message_id)
        if message.get("channel_id") != channel or message.get("id") != message_id:
            raise InvalidCommand("対象メッセージが一致しません。")
        if not message.get("content") and not message.get("attachments"):
            raise InvalidCommand("この投稿には配信できる本文・添付ファイルがありません。")
        require_applied(self.works.save(source, channel, message_id, active=True, revision=context.job_id))
        return "作品を手動抽選・自動投稿の対象として登録しました。"
