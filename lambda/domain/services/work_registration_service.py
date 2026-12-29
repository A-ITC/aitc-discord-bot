"""抽選対象の作品を登録または解除する。"""

from domain.errors import InvalidCommand
from domain.services.command_validation import require_applied, text_channel
from ports.gatcha import SourceStore, WorkReader, WorkStore


def register_work(
    *,
    sources: SourceStore,
    works: WorkStore,
    reader: WorkReader,
    source_guild_id: str,
    channel_id: str,
    message_id: str,
    revision: str,
) -> None:
    """登録元と投稿内容を確認し、作品を抽選対象にする。"""
    # 有効な登録元だけを受け付ける。
    text_channel(reader, channel_id, source_guild_id)
    entry = sources.find_by_id(source_guild_id, channel_id)
    if entry is None or not entry.active:
        raise InvalidCommand(
            "先に gatcha channel add でこのチャンネルを登録してください。"
        )

    # 選択された投稿に配信できる内容があることを確認する。
    message = reader.message(channel_id, message_id)
    if message.channel_id != channel_id or message.id != message_id:
        raise InvalidCommand("対象メッセージが一致しません。")
    if not message.has_content:
        raise InvalidCommand("この投稿には配信できる本文・添付ファイルがありません。")
    require_applied(
        works.save(
            source_guild_id, channel_id, message_id, active=True, revision=revision
        )
    )


def remove_work(
    *,
    works: WorkStore,
    reader: WorkReader,
    source_guild_id: str,
    channel_id: str,
    message_id: str,
    revision: str,
) -> None:
    """保存済みの作品を確認し、抽選対象から外す。"""
    text_channel(reader, channel_id, source_guild_id)
    work = works.find_by_id(source_guild_id, channel_id, message_id)
    if work is not None and work.channel_id != channel_id:
        raise InvalidCommand("対象メッセージが一致しません。")

    # 未登録でも解除の世代を保存し、古い登録操作の反映を防ぐ。
    require_applied(
        works.save(
            source_guild_id, channel_id, message_id, active=False, revision=revision
        )
    )
