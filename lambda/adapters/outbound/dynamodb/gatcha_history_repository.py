from __future__ import annotations
from typing import TYPE_CHECKING

from application.mappers.history_identity_mapper import history_identity
from domain.value_objects.history_status import HistoryStatus
from domain.value_objects.history_identity import HistoryIdentity
from adapters.outbound.dynamodb.job_history_repository import JobHistoryRepository
from adapters.outbound.dynamodb.item_converters import gatcha_history
from domain.entities.gatcha_history import GatchaHistory

if TYPE_CHECKING:
    from application.dto.command_execution_dto import ExecutionJob, ScheduledMessageBody


class GatchaHistoryRepository(JobHistoryRepository[GatchaHistory]):
    """手動抽選と自動投稿の配信履歴を保存する。
    投稿先・登録元・実行種別で履歴を分け、直近の成功作品を取得する。
    配信済み状態から成功への確定を、同じ履歴アイテムの条件付き更新で行う。"""
    _data = staticmethod(gatcha_history)

    _UPDATE_FIELDS = JobHistoryRepository._UPDATE_FIELDS | {
        "source_channel_id",
        "message_id",
        "source_url",
        "posted_message_id",
        "posted_timestamp_ms",
        "posted_at",
    }

    @staticmethod
    def _history_partition(guild_id: str, source_guild_id: str, mode: str) -> str:
        """配信履歴のパーティションキーを生成する。"""
        return f"GATCHA_HISTORY|{guild_id}|{source_guild_id}|{mode}"

    def _partition(self, job: HistoryIdentity | ExecutionJob | ScheduledMessageBody) -> str:
        """履歴のパーティションキーを生成する。"""
        identity = history_identity(job)
        if not identity.is_posting:
            raise ValueError("Expected a posting job")
        return self._history_partition(identity.guild_id, identity.source_guild_id, identity.mode)

    def _metadata(self, job: HistoryIdentity | ExecutionJob | ScheduledMessageBody) -> dict[str, object]:
        """履歴に保存する識別情報を組み立てる。"""
        metadata = super()._metadata(job)
        metadata.pop("action")
        return {
            **metadata,
            "mode": history_identity(job).mode,
        }

    def list_recent_successes(self, guild_id: str, source_guild_id: str, mode: str, *, limit: int = 10) -> list[GatchaHistory]:
        return self._query(self._history_partition(guild_id, source_guild_id, mode),
                           latest=limit, status=HistoryStatus.SUCCESS.value)

    def complete_delivery(self, job: HistoryIdentity | ExecutionJob | ScheduledMessageBody) -> None:
        # Metadata and execution state share an item; a single update is atomic.
        """配信済みの履歴を成功状態へ確定する。"""
        self._table.update_item(Key=self._key(job), UpdateExpression="SET #s = :done, #result = :result",
                                ConditionExpression="#s = :delivered OR #s = :done",
                                ExpressionAttributeNames={"#s": "status", "#result": "result"},
                                ExpressionAttributeValues={
                                    ":done": HistoryStatus.SUCCESS.value,
                                    ":delivered": HistoryStatus.DELIVERED.value,
                                    ":result": "completed",
                                })
