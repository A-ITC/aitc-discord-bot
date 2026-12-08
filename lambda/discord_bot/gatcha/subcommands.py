"""Management operations with only the repositories each operation needs."""
from dataclasses import dataclass

from .errors import InvalidCommand
from .jobs import ManagementJob
from .ports import SourceStore, WorkStore, TimerStore, WorkReader


def text_channel(discord, channel_id, guild_id):
    channel = discord.channel(channel_id)
    if channel.get("guild_id") != guild_id or channel.get("type") not in (0, 5):
        raise InvalidCommand("対象サーバーのテキストチャンネルを指定してください。スレッドは対象外です。")
    return channel


def require_applied(applied):
    if not applied:
        raise InvalidCommand("より新しい管理操作が反映済みのため、この操作は適用しませんでした。")


@dataclass
class ChannelAddSubcommand:
    """実行チャンネルを作品の登録元として追加する管理操作。
    登録元ギルドの対象チャンネルであることを確認する。
    Interaction IDを世代として有効化を保存し、結果の案内文を返す。"""
    sources: SourceStore
    reader: WorkReader
    source_guild: str

    def execute(self, job: ManagementJob):
        channel = job["channel_id"]
        text_channel(self.reader, channel, self.source_guild)
        require_applied(self.sources.save(self.source_guild, channel, active=True, revision=job["id"]))
        return "このチャンネルを登録元に追加しました。"


@dataclass
class ChannelRemoveSubcommand:
    """実行チャンネルを作品の登録元から除外する管理操作。
    対象チャンネルを確認し、世代付きで登録元を無効化する。
    個々の作品登録は保持し、再追加後に再利用できるようにする。"""
    sources: SourceStore
    reader: WorkReader
    source_guild: str

    def execute(self, job: ManagementJob):
        channel = job["channel_id"]
        text_channel(self.reader, channel, self.source_guild)
        require_applied(self.sources.save(self.source_guild, channel, active=False, revision=job["id"]))
        return "このチャンネルの作品を抽選対象から外しました。"


@dataclass
class RegisterSubcommand:
    """選択されたメッセージを抽選対象の作品として登録する。
    登録元の有効状態、対象投稿の一致、本文または添付の存在を確認する。
    世代付きで作品を有効化し、通知用の案内文を返す。"""
    sources: SourceStore
    works: WorkStore
    reader: WorkReader
    source_guild: str

    def execute(self, job: ManagementJob):
        channel, message_id = job["channel_id"], job["args"]["message_id"]
        text_channel(self.reader, channel, self.source_guild)
        source = self.sources.find_by_id(self.source_guild, channel)
        if source is None or not source.active:
            raise InvalidCommand("先に gatcha channel add でこのチャンネルを登録してください。")
        message = self.reader.message(channel, message_id)
        if message.get("channel_id") != channel or message.get("id") != message_id:
            raise InvalidCommand("対象メッセージが一致しません。")
        if not message.get("content") and not message.get("attachments"):
            raise InvalidCommand("この投稿には配信できる本文・添付ファイルがありません。")
        require_applied(self.works.save(self.source_guild, channel, message_id, active=True, revision=job["id"]))
        return "作品を手動抽選・自動投稿の対象として登録しました。"


@dataclass
class RemoveSubcommand:
    """選択されたメッセージを作品の抽選対象から外す。
    登録元ギルドとチャンネルを確認して対象作品を識別する。
    世代付きの無効化情報を保存し、古い登録操作による復活を防ぐ。"""
    works: WorkStore
    reader: WorkReader
    source_guild: str

    def execute(self, job: ManagementJob):
        channel, message_id = job["channel_id"], job["args"]["message_id"]
        text_channel(self.reader, channel, self.source_guild)
        work = self.works.find_by_id(self.source_guild, channel, message_id)
        if work is not None and work.channel_id != channel:
            raise InvalidCommand("対象メッセージが一致しません。")
        require_applied(self.works.save(self.source_guild, channel, message_id, active=False, revision=job["id"]))
        return "作品を抽選対象から外しました。"


def destination_guild(job, allowed):
    guild = job["args"]["guild"]
    if guild not in allowed:
        raise InvalidCommand("投稿先は許可済みサーバーから指定してください。")
    return guild


@dataclass
class TimerConfigSubcommand:
    """指定ギルドの自動投稿先と週一回の投稿枠を設定する。
    許可済みの投稿先と対象チャンネルを確認する。
    登録元・投稿枠・設定世代をまとめて置換し、案内文を返す。"""
    timers: TimerStore
    reader: WorkReader
    guild_ids: set[str]

    def execute(self, job: ManagementJob):
        guild, args = destination_guild(job, self.guild_ids), job["args"]
        text_channel(self.reader, args["channel"], guild)
        require_applied(self.timers.save(guild, channel_id=args["channel"], source_guild_id=job["source_guild_id"],
                                        slots=args["slots"], revision=job["id"]))
        return "投稿先チャンネルと曜日・時刻を置き換えました（JST、週1枠）。"


@dataclass
class TimerRemoveSubcommand:
    """指定ギルドの自動投稿を停止する管理操作。
    投稿先が許可済みギルドであることを確認する。
    停止世代を保存し、以前の設定ジョブが後から適用されることを防ぐ。"""
    timers: TimerStore
    guild_ids: set[str]

    def execute(self, job: ManagementJob):
        require_applied(self.timers.stop(destination_guild(job, self.guild_ids), revision=job["id"]))
        return "このサーバーの自動投稿を停止しました。"
