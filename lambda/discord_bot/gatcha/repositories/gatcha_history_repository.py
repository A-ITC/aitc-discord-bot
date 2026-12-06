from ..valueobjects.history_status import HistoryStatus
from ...commands.history import is_gatcha_post
from .job_history_repository import JobHistoryRepository
from .item_converters import gatcha_history
from ..valueobjects.gatcha_history import GatchaHistory


class GatchaHistoryRepository(JobHistoryRepository[GatchaHistory]):
    _data = staticmethod(gatcha_history)

    _UPDATE_FIELDS = JobHistoryRepository._UPDATE_FIELDS | {
        "source_channel_id", "message_id", "source_url", "posted_message_id",
        "posted_timestamp_ms", "posted_at",
    }

    @staticmethod
    def _history_partition(guild_id, source_guild_id, mode):
        return f"GATCHA_HISTORY|{guild_id}|{source_guild_id}|{mode}"

    def _partition(self, job):
        if not is_gatcha_post(job):
            raise ValueError("Expected a posting job")
        mode = "AUTO" if job["action"]["sub_command"] == "auto" else "MANUAL"
        return self._history_partition(job["guild_id"], job["source_guild_id"], mode)

    def _metadata(self, job):
        metadata = super()._metadata(job)
        metadata.pop("action")
        return {**metadata, "mode": "AUTO" if job["action"]["sub_command"] == "auto" else "MANUAL"}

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
