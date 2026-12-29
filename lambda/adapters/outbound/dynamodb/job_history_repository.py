"""Common execution state operations for posting and command histories."""

from __future__ import annotations
from typing import TYPE_CHECKING

from application.mappers.history_identity_mapper import history_identity
from botocore.exceptions import ClientError

from domain.value_objects.history_status import HistoryStatus
from domain.entities.job_history import JobHistory
from domain.value_objects.history_identity import HistoryIdentity
from adapters.outbound.dynamodb.dynamo_repository import DynamoRepository, conditional

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import Any
    from application.dto.command_execution_dto import ExecutionJob, ScheduledMessageBody


class JobHistoryRepository[T: JobHistory](DynamoRepository[T]):
    """投稿履歴とコマンド履歴に共通する実行状態の保存を担当する。
    固定キーの生成・リース取得・条件付き状態遷移を提供する。
    保存可能な属性を制限し、返信Tokenやジョブの識別情報の変更を拒否する。"""

    _UPDATE_FIELDS = frozenset(
        (
            "status",
            "leaseUntil",
            "result",
            "notification_text",
            "completion_status",
        )
    )

    def _partition(
        self, job: HistoryIdentity | ExecutionJob | ScheduledMessageBody
    ) -> str:
        """履歴のパーティションキーを生成する。"""
        raise NotImplementedError

    def _key(
        self, job: HistoryIdentity | ExecutionJob | ScheduledMessageBody
    ) -> dict[str, str]:
        """対象データの保存キーを生成する。"""
        identity = history_identity(job)
        return {
            "PK": self._partition(identity),
            "SK": f"{identity.timestamp_ms:016d}|{identity.job_id}",
        }

    def _metadata(
        self, job: HistoryIdentity | ExecutionJob | ScheduledMessageBody
    ) -> dict[str, object]:
        """履歴に保存する識別情報を組み立てる。"""
        identity = history_identity(job)
        metadata: dict[str, object] = {
            "job_id": identity.job_id,
            "action": {
                "command": identity.action.command,
                "sub_command": identity.action.sub_command,
            },
            "timestamp": identity.timestamp_ms,
            "guild_id": identity.guild_id,
            "channel_id": identity.channel_id,
        }
        if identity.source_guild_id is not None:
            metadata["source_guild_id"] = identity.source_guild_id
        return metadata

    def find_by_job(
        self, job: HistoryIdentity | ExecutionJob | ScheduledMessageBody
    ) -> T | None:
        """指定ジョブの履歴を取得する。"""
        key = self._key(job)
        return self._get(key["PK"], key["SK"])

    def _update_request(
        self,
        job: HistoryIdentity | ExecutionJob | ScheduledMessageBody,
        **values: object,
    ) -> dict[str, Any]:
        """更新可能な属性を検証して更新要求を生成する。"""
        if values.keys() - self._UPDATE_FIELDS:
            raise ValueError("Unsupported history attributes")
        if "status" in values:
            if not isinstance(values["status"], HistoryStatus):
                raise TypeError("status must be a HistoryStatus")
            values["status"] = values["status"].value
        values = {
            **self._metadata(job),
            **values,
        }
        return dict(
            Key=self._key(job),
            UpdateExpression="SET "
            + ", ".join(f"#k{i} = :v{i}" for i in range(len(values))),
            ExpressionAttributeNames={f"#k{i}": key for i, key in enumerate(values)},
            ExpressionAttributeValues={
                f":v{i}": value for i, value in enumerate(values.values())
            },
        )

    def update(
        self,
        job: HistoryIdentity | ExecutionJob | ScheduledMessageBody,
        **values: object,
    ) -> None:
        """指定ジョブの履歴属性を更新する。"""
        self._table.update_item(**self._update_request(job, **values))

    def transition(
        self,
        identity: HistoryIdentity,
        *,
        from_states: Iterable[HistoryStatus],
        status: HistoryStatus,
        **values: object,
    ) -> bool:
        """Compare and change one execution state atomically."""
        request = self._update_request(identity, status=status, **values)
        request["ExpressionAttributeNames"]["#state"] = "status"
        allowed = []
        for index, state in enumerate(from_states):
            key = f":from{index}"
            request["ExpressionAttributeValues"][key] = state.value
            allowed.append(key)
        try:
            self._table.update_item(
                **request,
                ConditionExpression="attribute_exists(PK) AND #state IN ("
                + ", ".join(allowed)
                + ")",
            )
            return True
        except ClientError as error:
            if not conditional(error):
                raise
            return False

    def complete_delivery(
        self, job: HistoryIdentity | ExecutionJob | ScheduledMessageBody
    ) -> None:
        """投稿済みの履歴を条件付きで成功に確定する。"""
        self._table.update_item(
            Key=self._key(job),
            UpdateExpression="SET #s = :done, #result = :result",
            ConditionExpression="#s = :delivered OR #s = :done",
            ExpressionAttributeNames={
                "#s": "status",
                "#result": "result",
            },
            ExpressionAttributeValues={
                ":done": HistoryStatus.SUCCESS.value,
                ":delivered": HistoryStatus.DELIVERED.value,
                ":result": "completed",
            },
        )

    def claim(
        self, job: HistoryIdentity | ExecutionJob | ScheduledMessageBody, now: int
    ) -> T | None:
        """指定時刻を基準に処理権を取得する。"""
        try:
            update = self._update_request(
                job, status=HistoryStatus.RUNNING, leaseUntil=now + 80
            )
            update["ExpressionAttributeNames"]["#s"] = "status"
            update["ExpressionAttributeValues"].update(
                {
                    ":running": HistoryStatus.RUNNING.value,
                    ":retry": HistoryStatus.RETRY.value,
                    ":queued": HistoryStatus.QUEUED.value,
                    ":now": now,
                }
            )
            response = self._table.update_item(
                **update,
                ConditionExpression="attribute_not_exists(PK) OR #s = :queued OR #s = :retry OR (#s = :running AND leaseUntil < :now)",
                ReturnValues="ALL_NEW",
            )
            return self._data(response["Attributes"])
        except ClientError as error:
            if not conditional(error):
                raise
            return None
