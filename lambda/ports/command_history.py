"""受付履歴と手動抽選のコマンド履歴を更新する契約。"""

from typing import Protocol

from domain.value_objects.history_identity import HistoryIdentity
from domain.value_objects.history_status import HistoryStatus


class CommandHistory(Protocol):
    """コマンドの受付から実行結果の確定までの履歴を管理する。"""

    def receive(self, identity: HistoryIdentity) -> None:
        """コマンドの受付を記録し、重複受信時は既存の履歴を保持する。"""
        ...

    def record_intake_failure(
        self, identity: HistoryIdentity, *, retry: bool, result: str
    ) -> bool:
        """受付の失敗を再試行待ちまたは失敗として記録し、更新できたかを返す。"""
        ...

    def update_pending(
        self,
        identity: HistoryIdentity,
        *,
        status: HistoryStatus,
        after_delivery: bool = False,
        **values: object,
    ) -> bool:
        """完了済みの履歴を保護しながら処理中の履歴を更新し、更新できたかを返す。"""
        ...
