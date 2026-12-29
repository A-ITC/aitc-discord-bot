"""作品の登録元チャンネルを管理する。"""

from domain.services.command_validation import require_applied, text_channel
from ports.gatcha import SourceStore, WorkReader


def set_source_channel_active(
    *,
    sources: SourceStore,
    reader: WorkReader,
    source_guild_id: str,
    channel_id: str,
    active: bool,
    revision: str,
) -> None:
    """登録元チャンネルを確認し、指定された世代で追加または解除する。"""
    text_channel(reader, channel_id, source_guild_id)
    require_applied(
        sources.save(source_guild_id, channel_id, active=active, revision=revision)
    )
