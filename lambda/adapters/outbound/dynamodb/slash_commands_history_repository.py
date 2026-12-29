from __future__ import annotations
from typing import TYPE_CHECKING

from application.mappers.history_identity_mapper import history_identity
from botocore.exceptions import ClientError

from domain.value_objects.history_status import HistoryStatus
from domain.value_objects.history_identity import HistoryIdentity
from adapters.outbound.dynamodb.dynamo_repository import conditional
from adapters.outbound.dynamodb.job_history_repository import JobHistoryRepository
from adapters.outbound.dynamodb.item_converters import slash_commands_history
from domain.entities.slash_commands_history import SlashCommandsHistory

if TYPE_CHECKING:
    from collections.abc import Iterable
    from application.dto.command_execution_dto import ExecutionJob, ScheduledMessageBody


class SlashCommandsHistoryRepository(JobHistoryRepository[SlashCommandsHistory]):
    """コマンドの受付と実行結果を実行ギルドごとに保存する。
    操作名と対象情報を記録し、受信の重複で既存履歴を初期化しない。
    受付失敗の記録では、ワーカーが処理中または完了した状態を保護する。"""

    _data = staticmethod(slash_commands_history)

    def _partition(
        self, job: HistoryIdentity | ExecutionJob | ScheduledMessageBody
    ) -> str:
        """履歴のパーティションキーを生成する。"""
        identity = history_identity(job)
        if identity.is_posting and identity.mode == "AUTO":
            raise ValueError("Automatic posts are not slash commands")
        return f"SLASH_COMMANDS_HISTORY|{identity.guild_id}"

    def _metadata(
        self, job: HistoryIdentity | ExecutionJob | ScheduledMessageBody
    ) -> dict[str, object]:
        """履歴に保存する識別情報を組み立てる。"""
        identity = history_identity(job)
        metadata = super()._metadata(identity)
        for name in ("target_guild_id", "target_channel_id", "target_message_id"):
            if (value := getattr(identity, name)) is not None:
                metadata[name] = value
        if identity.target_slots:
            metadata["target_slots"] = [
                {
                    "day": slot.day,
                    "hour": slot.hour,
                }
                for slot in identity.target_slots
            ]
        return metadata

    def record_intake_failure(
        self, identity: HistoryIdentity, *, retry: bool, result: str
    ) -> bool:
        """An intake retry must never reopen a job already owned by a worker."""
        return self._update_pending(
            identity,
            status=HistoryStatus.RETRY if retry else HistoryStatus.FAILED,
            result=result,
            extra_protected=(
                HistoryStatus.RUNNING,
                HistoryStatus.SENDING,
                HistoryStatus.DETAILS_SENDING,
                HistoryStatus.NOTIFYING,
            ),
        )

    def receive(
        self, job: HistoryIdentity | ExecutionJob | ScheduledMessageBody
    ) -> None:
        """Persist receipt once without resetting a retried interaction's state."""
        try:
            self._table.put_item(
                Item={
                    **self._key(job),
                    **self._metadata(job),
                    "status": HistoryStatus.QUEUED.value,
                },
                ConditionExpression="attribute_not_exists(PK)",
            )
        except ClientError as error:
            if not conditional(error):
                raise

    def update_pending(
        self,
        job: HistoryIdentity | ExecutionJob | ScheduledMessageBody,
        *,
        status: HistoryStatus,
        after_delivery: bool = False,
        **values: object,
    ) -> bool:
        """完了状態を保護して処理中の履歴を更新する。"""
        return self._update_pending(
            job, status=status, protect_delivered=not after_delivery, **values
        )

    def _update_pending(
        self,
        job: HistoryIdentity | ExecutionJob | ScheduledMessageBody,
        *,
        status: HistoryStatus,
        extra_protected: Iterable[HistoryStatus] = (),
        protect_delivered: bool = True,
        **values: object,
    ) -> bool:
        """Record a result without regressing an already completed command."""
        if status == HistoryStatus.SUCCESS:
            values.setdefault("result", "completed")
        update = self._update_request(job, status=status, **values)
        update["ExpressionAttributeNames"]["#s"] = "status"
        protected = [state for state in HistoryStatus if state.is_terminal] + list(
            extra_protected
        )
        if status != HistoryStatus.SUCCESS and protect_delivered:
            protected.append(HistoryStatus.DELIVERED)
        conditions = []
        for index, state in enumerate(protected):
            key = f":protected{index}"
            update["ExpressionAttributeValues"][key] = state.value
            conditions.append(f"#s <> {key}")
        try:
            self._table.update_item(
                **update,
                ConditionExpression="attribute_not_exists(PK) OR ("
                + " AND ".join(conditions)
                + ")",
            )
            return True
        except ClientError as error:
            if not conditional(error):
                raise
            return False
