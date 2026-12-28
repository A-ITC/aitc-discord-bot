"""Read and write the bot's master data without depending on the Web API."""
from collections.abc import Mapping
from domain.value_objects.member_mapping import MemberMapping
from adapters.inbound.discord.snowflake import SnowflakeValidator, validate_discord_id
from adapters.outbound.dynamodb.dynamo_repository import DynamoRepository
from adapters.outbound.dynamodb.item_converters import string


class MemberMappingRepository(DynamoRepository[MemberMapping]):
    """Bot所有の対応表でDiscord IDとWebメンバーIDを結び付ける。
    強い整合性の取得と、管理用の保存・削除を提供する。
    未登録と不正データ・保存先の障害を区別し、Web APIへは依存しない。"""
    @staticmethod
    def _data(item: Mapping[str, object]) -> MemberMapping:
        return MemberMapping(
            discord_id=string(item, "discordId"), 
            member_id=string(item, "memberId"),
            identifiers=SnowflakeValidator())

    @staticmethod
    def _key(discord_id: str):
        """対象データの保存キーを生成する。"""
        return {
            "PK": f"DISCORD#{validate_discord_id(discord_id)}",
            "SK": "-",
        }

    def find_by_discord_id(self, discord_id: str) -> MemberMapping | None:
        key = self._key(discord_id)
        mapping = self._get(key["PK"], key["SK"])
        if mapping is None:
            return None
        if mapping.discord_id != discord_id:
            raise ValueError("Stored Discord member mapping does not match its key")
        return mapping

    def resolve(self, discord_id: str) -> str | None:
        mapping = self.find_by_discord_id(discord_id)
        return mapping.member_id if mapping is not None else None

    def save(self, mapping: MemberMapping):
        self._table.put_item(Item={
            **self._key(mapping.discord_id),
            "discordId": mapping.discord_id,
            "memberId": mapping.member_id,
        })

    def delete(self, discord_id: str):
        """指定した対応表のデータを削除する。"""
        self._table.delete_item(Key=self._key(discord_id))
