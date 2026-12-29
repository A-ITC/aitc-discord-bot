from adapters.outbound.dynamodb.dynamo_repository import DynamoRepository
from adapters.outbound.dynamodb.item_converters import source_channel
from domain.entities.source_channel import SourceChannel


class SourceChannelRepository(DynamoRepository[SourceChannel]):
    """登録元ギルドごとの作品チャンネル設定を保存する。
    個別取得と有効なチャンネルの列挙を提供する。
    管理操作の世代を比較し、古い操作による設定の上書きを防ぐ。"""

    _data = staticmethod(source_channel)

    def find_by_id(self, guild_id: str, channel_id: str) -> SourceChannel | None:
        return self._get(f"SOURCES|{guild_id}", channel_id)

    def list_active(self, guild_id: str) -> list[SourceChannel]:
        return [item for item in self._query(f"SOURCES|{guild_id}") if item.active]

    def save(
        self, guild_id: str, channel_id: str, *, active: bool, revision: str
    ) -> bool:
        """指定した管理操作を世代付きで保存する。"""
        return self._save_revision(
            f"SOURCES|{guild_id}",
            channel_id,
            revision,
            channel_id=channel_id,
            active=active,
        )
