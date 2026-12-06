"""Management subcommands, each owning its validation and repository operations."""
from .errors import InvalidCommand


def text_channel(discord, channel_id, guild_id):
    channel = discord.channel(channel_id)
    if channel.get("guild_id") != guild_id or channel.get("type") not in (0, 5):
        raise InvalidCommand("対象サーバーのテキストチャンネルを指定してください。スレッドは対象外です。")
    return channel


class Subcommand:
    def __init__(self, repositories, discord, source_guild, guild_ids):
        self.repositories, self.discord = repositories, discord
        self.source_guild, self.guild_ids = source_guild, guild_ids

    @staticmethod
    def require_applied(applied):
        if not applied:
            raise InvalidCommand("より新しい管理操作が反映済みのため、この操作は適用しませんでした。")

    def source_channel(self, job):
        channel_id = job["channel_id"]
        text_channel(self.discord, channel_id, self.source_guild)
        return channel_id

    def destination_guild(self, job):
        guild_id = job["args"]["guild"]
        if guild_id not in self.guild_ids:
            raise InvalidCommand("投稿先は許可済みサーバーから指定してください。")
        return guild_id


class ChannelAddSubcommand(Subcommand):
    def execute(self, job):
        channel_id = self.source_channel(job)
        self.require_applied(self.repositories.sources.save(
            self.source_guild, channel_id, active=True, revision=job["id"]))
        return "このチャンネルを登録元に追加しました。"


class ChannelRemoveSubcommand(Subcommand):
    def execute(self, job):
        channel_id = self.source_channel(job)
        self.require_applied(self.repositories.sources.save(
            self.source_guild, channel_id, active=False, revision=job["id"]))
        return "このチャンネルの作品を抽選対象から外しました。"


class RegisterSubcommand(Subcommand):
    def execute(self, job):
        channel_id = self.source_channel(job)
        message_id = job["args"]["message_id"]
        source = self.repositories.sources.find_by_id(self.source_guild, channel_id)
        if source is None or not source.active:
            raise InvalidCommand("先に gatcha channel add でこのチャンネルを登録してください。")
        message = self.discord.message(channel_id, message_id)
        if message.get("channel_id") != channel_id or message.get("id") != message_id:
            raise InvalidCommand("対象メッセージが一致しません。")
        if not message.get("content") and not message.get("attachments"):
            raise InvalidCommand("この投稿には配信できる本文・添付ファイルがありません。")
        self.require_applied(self.repositories.works.save(
            self.source_guild, channel_id, message_id, active=True, revision=job["id"]))
        return "作品を手動抽選・自動投稿の対象として登録しました。"


class RemoveSubcommand(Subcommand):
    def execute(self, job):
        channel_id = self.source_channel(job)
        message_id = job["args"]["message_id"]
        work = self.repositories.works.find_by_id(self.source_guild, channel_id, message_id)
        if work is not None and work.channel_id != channel_id:
            raise InvalidCommand("対象メッセージが一致しません。")
        self.require_applied(self.repositories.works.save(
            self.source_guild, channel_id, message_id, active=False, revision=job["id"]))
        return "作品を抽選対象から外しました。"


class TimerConfigSubcommand(Subcommand):
    def execute(self, job):
        guild_id = self.destination_guild(job)
        args = job["args"]
        text_channel(self.discord, args["channel"], guild_id)
        self.require_applied(self.repositories.timers.save(
            guild_id, channel_id=args["channel"], source_guild_id=job["source_guild_id"],
            slots=args["slots"], revision=job["id"]))
        return "投稿先チャンネルと曜日・時刻を置き換えました（JST、週1枠）。"


class TimerRemoveSubcommand(Subcommand):
    def execute(self, job):
        guild_id = self.destination_guild(job)
        self.require_applied(self.repositories.timers.stop(guild_id, revision=job["id"]))
        return "このサーバーの自動投稿を停止しました。"


SUBCOMMANDS = {
    "channel add": ChannelAddSubcommand,
    "channel remove": ChannelRemoveSubcommand,
    "register": RegisterSubcommand,
    "remove": RemoveSubcommand,
    "timer config": TimerConfigSubcommand,
    "timer remove": TimerRemoveSubcommand,
}
