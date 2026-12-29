"""問い合わせの共通設定と本文を含まない履歴を保存する。"""

from __future__ import annotations
from typing import TYPE_CHECKING

from botocore.exceptions import ClientError

from adapters.outbound.dynamodb.dynamo_repository import DynamoRepository, conditional
from domain.value_objects.discord_id import DiscordId
from domain.value_objects.mail import MailDestination

if TYPE_CHECKING:
    from collections.abc import Mapping
    from domain.value_objects.mail import Inquiry


class MailRepository(DynamoRepository):
    """設定を世代付きで更新し、問い合わせの処理権を一度だけ取得する。"""

    @staticmethod
    def _data(item: Mapping[str, object]) -> MailDestination:
        """保存された送信先のIDを検証して値オブジェクトへ変換する。"""
        return MailDestination(
            DiscordId(item["guild_id"]).value, DiscordId(item["channel_id"]).value
        )

    def destination(self) -> MailDestination | None:
        """環境内で共通の送信先を強い整合性で読む。"""
        return self._get("MAIL_CONFIG", "DESTINATION")

    def configure(self, destination: MailDestination, revision: str) -> bool:
        """古い設定操作で上書きされないように保存する。"""
        return self._save_revision(
            "MAIL_CONFIG",
            "DESTINATION",
            revision,
            guild_id=destination.guild_id,
            channel_id=destination.channel_id,
        )

    def claim(self, inquiry: Inquiry, destination: MailDestination) -> bool:
        """本文や表示名を含めずに送信メタデータを一度だけ作成する。"""
        try:
            self._table.put_item(
                Item={
                    "PK": "MAIL_HISTORY",
                    "SK": inquiry.interaction_id,
                    "user_id": inquiry.user_id,
                    "guild_id": inquiry.guild_id,
                    "channel_id": inquiry.channel_id,
                    "destination_guild_id": destination.guild_id,
                    "destination_channel_id": destination.channel_id,
                    "category": inquiry.category.value,
                    "timestamp": inquiry.timestamp_ms,
                    "status": "PREPARING",
                },
                ConditionExpression="attribute_not_exists(PK)",
            )
            return True
        except ClientError as error:
            if conditional(error):
                return False
            raise

    def finish(self, interaction_id: str, status: str, message_id: str = "") -> None:
        """本文を含まない処理状態と投稿IDを更新する。"""
        self._table.update_item(
            Key={
                "PK": "MAIL_HISTORY",
                "SK": interaction_id,
            },
            UpdateExpression="SET #status = :status, message_id = :message_id",
            ExpressionAttributeNames={
                "#status": "status",
            },
            ExpressionAttributeValues={
                ":status": status,
                ":message_id": message_id,
            },
            ConditionExpression="attribute_exists(PK)",
        )

    def status(self, interaction_id: str) -> str:
        """重複したイベントに保存済みの状態を返す。"""
        item = self._table.get_item(
            Key={
                "PK": "MAIL_HISTORY",
                "SK": interaction_id,
            },
            ConsistentRead=True,
        ).get("Item", {})
        return item.get("status", "UNKNOWN")
