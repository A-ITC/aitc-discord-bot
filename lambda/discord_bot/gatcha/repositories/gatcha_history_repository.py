from ..valueobjects.history_status import HistoryStatus
from ..jobs import HistoryIdentity
from .job_history_repository import JobHistoryRepository
from .item_converters import gatcha_history
from ..valueobjects.gatcha_history import GatchaHistory


class GatchaHistoryRepository(JobHistoryRepository[GatchaHistory]):
    """手動抽選と自動投稿の配信履歴を保存する。
    投稿先・登録元・実行種別で履歴を分け、直近の成功作品を取得する。
    配信済み状態から成功への確定を、同じ履歴アイテムの条件付き更新で行う。"""
    _data = staticmethod(gatcha_history)

    _UPDATE_FIELDS = JobHistoryRepository._UPDATE_FIELDS | {
        "source_channel_id", "message_id", "source_url", "posted_message_id",
        "posted_timestamp_ms", "posted_at",
    }

    @staticmethod
    def _history_partition(guild_id, source_guild_id, mode):
        return f"GATCHA_HISTORY|{guild_id}|{source_guild_id}|{mode}"

    def _partition(self, job):
        identity = HistoryIdentity.from_job(job)
        if not identity.is_posting:
            raise ValueError("Expected a posting job")
        return self._history_partition(identity.guild_id, identity.source_guild_id, identity.mode)

    def _metadata(self, job):
        metadata = super()._metadata(job)
        metadata.pop("action")
        return {**metadata, "mode": HistoryIdentity.from_job(job).mode}

    def list_recent_successes(self, guild_id: str, source_guild_id: str, mode: str, *, limit: int = 10) -> list[GatchaHistory]:
        return self._query(self._history_partition(guild_id, source_guild_id, mode),
                           latest=limit, status=HistoryStatus.SUCCESS.value)

    def complete_delivery(self, job):
        # Metadata and execution state share an item; a single update is atomic.
        self._table.update_item(Key=self._key(job), UpdateExpression="SET #s = :done",
                                ConditionExpression="#s = :delivered OR #s = :done",
                                ExpressionAttributeNames={"#s": "status"},
                                ExpressionAttributeValues={":done": HistoryStatus.SUCCESS.value,
                                                           ":delivered": HistoryStatus.DELIVERED.value})
