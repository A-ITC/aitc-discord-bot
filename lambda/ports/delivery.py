"""配信で必要な履歴照会と、所有者付きロック。"""
from typing import Protocol

from domain.entities.gatcha_history import GatchaHistory


class DeliveryHistory(Protocol):
    def list_recent_successes(self, guild_id: str, source_guild_id: str, mode: str,
                              *, limit: int = 10) -> list[GatchaHistory]: ...


class DeliveryLocks(Protocol):
    def acquire(self, guild_id: str, source_guild_id: str, mode: str, job_id: str, now: int) -> None: ...
    def release(self, guild_id: str, source_guild_id: str, mode: str, job_id: str) -> None: ...
