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
    """ジョブの実行履歴を保存し、処理権の取得と状態遷移を原子的に行う。"""

    def find_by_job(self, identity: HistoryIdentity) -> JobHistory | None:
        """指定したジョブの履歴を取得し、履歴がなければNoneを返す。"""
        ...

    def claim(self, identity: HistoryIdentity, now: int) -> JobHistory | None:
        """ジョブの処理権を取得して実行中の履歴を返し、取得できなければNoneを返す。"""
        ...

    def transition(
        self,
        identity: HistoryIdentity,
        *,
        from_states: Iterable[HistoryStatus],
        status: HistoryStatus,
        **values: object,
    ) -> bool:
        """現在の状態が許可された遷移元に含まれる場合だけ履歴を更新し、成否を返す。"""
        ...

    def complete_delivery(self, identity: HistoryIdentity) -> None:
        """配信済みの履歴を成功状態に確定する。"""
        ...
