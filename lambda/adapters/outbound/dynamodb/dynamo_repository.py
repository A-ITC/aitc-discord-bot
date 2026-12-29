"""Shared DynamoDB operations; concrete repositories own keys and item schemas."""

from __future__ import annotations
from typing import TYPE_CHECKING

from collections.abc import Mapping

from botocore.exceptions import ClientError
from application.support.time_budget import bounded_timeout

if TYPE_CHECKING:
    from typing import Any


def conditional(error: BaseException) -> bool:
    """条件付き更新の競合による例外かを判定する。"""
    return (
        isinstance(error, ClientError)
        and error.response["Error"]["Code"] == "ConditionalCheckFailedException"
    )


class DynamoRepository[T]:
    """DynamoDBを利用するRepositoryの共通操作を提供する。
    強い整合性の取得・ページング付きQuery・世代付き保存を扱う。
    具体的なキーと値への変換は派生Repositoryが担当する。"""

    def __init__(self, *, table: Any) -> None:
        """処理に必要な依存関係と設定を保持する。"""
        self._table = table

    @staticmethod
    def _data(item: Mapping[str, object]) -> T:
        raise NotImplementedError

    def _get(self, pk: str, sk: str) -> T | None:
        bounded_timeout(5)
        item = self._table.get_item(
            Key={
                "PK": pk,
                "SK": sk,
            },
            ConsistentRead=True,
        ).get("Item")
        bounded_timeout(5)
        return self._data(item) if item is not None else None

    def _query(
        self,
        pk: str,
        *,
        prefix: str | None = None,
        latest: int | None = None,
        status: str | None = None,
    ) -> list[T]:
        """条件に一致するアイテムをページ単位で取得する。"""
        kwargs = {
            "KeyConditionExpression": "PK = :pk",
            "ExpressionAttributeValues": {":pk": pk},
            "ConsistentRead": True,
        }
        if prefix is not None:
            kwargs["KeyConditionExpression"] += " AND begins_with(SK, :prefix)"
            kwargs["ExpressionAttributeValues"][":prefix"] = prefix
        if status is not None:
            kwargs.update(
                FilterExpression="#status = :status",
                ExpressionAttributeNames={"#status": "status"},
            )
            kwargs["ExpressionAttributeValues"][":status"] = status
        if latest is not None:
            kwargs.update(ScanIndexForward=False, Limit=latest)
        result: list[T] = []
        while True:
            bounded_timeout(5)
            page = self._table.query(**kwargs)
            bounded_timeout(5)
            result.extend(self._data(item) for item in page.get("Items", []))
            if latest is not None and len(result) >= latest:
                return result[:latest]
            if not page.get("LastEvaluatedKey"):
                return result
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
            if latest is not None:
                # Limit counts evaluated items, including failures filtered out above.
                kwargs["Limit"] = latest - len(result)

    def _save_revision(self, pk: str, sk: str, revision: str, **values: object) -> bool:
        """古い世代による上書きを防いで保存する。"""
        revision = str(revision).zfill(20)
        try:
            self._table.put_item(
                Item={
                    "PK": pk,
                    "SK": sk,
                    **values,
                    "revision": revision,
                },
                ConditionExpression="attribute_not_exists(#revision) OR #revision <= :revision",
                ExpressionAttributeNames={"#revision": "revision"},
                ExpressionAttributeValues={":revision": revision},
            )
            return True
        except ClientError as error:
            if conditional(error):
                return False
            raise
