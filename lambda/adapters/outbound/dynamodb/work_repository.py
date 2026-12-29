from botocore.exceptions import ClientError

from adapters.outbound.dynamodb.dynamo_repository import DynamoRepository, conditional
from adapters.outbound.dynamodb.item_converters import work
from domain.entities.work import Work


class WorkRepository(DynamoRepository[Work]):
    """登録元ギルド・チャンネル・メッセージで作品を識別して保存する。
    登録状態の取得・一覧・世代付きの登録解除を提供する。
    削除済み投稿の無効化では、管理操作の世代を維持する。"""

    _data = staticmethod(work)

    def find_by_id(
        self, guild_id: str, channel_id: str, message_id: str
    ) -> Work | None:
        return self._get(f"WORKS|{guild_id}", f"{channel_id}|{message_id}")

    def list_by_channel(self, guild_id: str, channel_id: str) -> list[Work]:
        return self._query(f"WORKS|{guild_id}", prefix=f"{channel_id}|")

    def save(
        self,
        guild_id: str,
        channel_id: str,
        message_id: str,
        *,
        active: bool,
        revision: str,
    ) -> bool:
        """指定した管理操作を世代付きで保存する。"""
        return self._save_revision(
            f"WORKS|{guild_id}",
            f"{channel_id}|{message_id}",
            revision,
            message_id=message_id,
            channel_id=channel_id,
            active=active,
        )

    def disable(self, guild_id: str, channel_id: str, message_id: str) -> None:
        """Retain deleted Discord works without changing the management revision."""
        try:
            self._table.update_item(
                Key={
                    "PK": f"WORKS|{guild_id}",
                    "SK": f"{channel_id}|{message_id}",
                },
                UpdateExpression="SET #active = :inactive",
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeNames={"#active": "active"},
                ExpressionAttributeValues={":inactive": False},
            )
        except ClientError as error:
            if not conditional(error):
                raise
