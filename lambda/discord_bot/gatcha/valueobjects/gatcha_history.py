from dataclasses import dataclass
from typing import Literal

from .job_history import JobHistory


@dataclass(frozen=True, slots=True, kw_only=True)
class GatchaHistory(JobHistory):
    mode: Literal["MANUAL", "AUTO"]
    source_channel_id: str | None = None
    message_id: str | None = None
    source_url: str | None = None
    posted_message_id: str | None = None
    posted_timestamp_ms: int | None = None
    posted_at: str | None = None
