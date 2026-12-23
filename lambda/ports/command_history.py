"""受付履歴と手動抽選のコマンド履歴を更新する契約。"""
from typing import Protocol

from domain.value_objects.history_identity import HistoryIdentity
from domain.value_objects.history_status import HistoryStatus


class CommandHistory(Protocol):
    def receive(self, identity: HistoryIdentity) -> None: ...
    def record_intake_failure(self, identity: HistoryIdentity, *, retry: bool, result: str) -> bool: ...
    def update_pending(self, identity: HistoryIdentity, *, status: HistoryStatus,
                       after_delivery: bool = False, **values: object) -> bool: ...
