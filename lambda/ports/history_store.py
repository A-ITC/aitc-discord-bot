"""Atomic lease and state persistence, using token-free business identities."""
from __future__ import annotations
from typing import TYPE_CHECKING

from typing import Protocol
from domain.value_objects.history_identity import HistoryIdentity
from domain.entities.job_history import JobHistory

if TYPE_CHECKING:
    from collections.abc import Iterable
    from domain.value_objects.history_status import HistoryStatus


class HistoryStore(Protocol):
    def find_by_job(self, identity: HistoryIdentity) -> JobHistory | None: ...
    def claim(self, identity: HistoryIdentity, now: int) -> JobHistory | None: ...
    def transition(
        self,
        identity: HistoryIdentity,
        *,
        from_states: Iterable[HistoryStatus],
        status: HistoryStatus,
        **values: object,
    ) -> bool: ...
    def complete_delivery(self, identity: HistoryIdentity) -> None: ...
