from botocore.exceptions import ClientError

from domain.errors import Retryable
from adapters.outbound.dynamodb.dynamo_repository import DynamoRepository, conditional


class DeliveryLockRepository(DynamoRepository[None]):
    """投稿先・登録元・実行種別ごとの配信ロックを管理する。
    期限付きの条件付き保存で、同じ範囲の抽選を直列化する。
    解放時は所有ジョブを照合し、別ジョブのロックを削除しない。"""

    def acquire(
        self, guild_id: str, source_guild_id: str, mode: str, job_id: str, now: int
    ) -> None:
        """所有者と有効期限を指定して配信ロックを取得する。"""
        try:
            self._table.put_item(
                Item={
                    "PK": f"LOCK|{guild_id}|{source_guild_id}|{mode}",
                    "SK": "STATE",
                    "owner": job_id,
                    "until": now + 80,
                },
                ConditionExpression="attribute_not_exists(PK) OR #until < :now",
                ExpressionAttributeNames={"#until": "until"},
                ExpressionAttributeValues={":now": now},
            )
        except ClientError as error:
            if conditional(error):
                raise Retryable("guild_busy") from None
            raise

    def release(
        self, guild_id: str, source_guild_id: str, mode: str, job_id: str
    ) -> None:
        """所有者が一致する配信ロックを解放する。"""
        try:
            self._table.delete_item(
                Key={
                    "PK": f"LOCK|{guild_id}|{source_guild_id}|{mode}",
                    "SK": "STATE",
                },
                ConditionExpression="#owner = :owner",
                ExpressionAttributeNames={"#owner": "owner"},
                ExpressionAttributeValues={":owner": job_id},
            )
        except ClientError as error:
            if not conditional(error):
                raise
