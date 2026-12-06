from dataclasses import dataclass

from .history_status import HistoryStatus


@dataclass(frozen=True, slots=True, kw_only=True)
class JobHistory:
    job_id: str
    timestamp: int
    guild_id: str
    channel_id: str
    status: HistoryStatus
    source_guild_id: str | None = None
    lease_until: int | None = None
    result: str | None = None
