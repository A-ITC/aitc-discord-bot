"""Validated execution states shared by posting and management histories."""
from enum import Enum


class HistoryStatus(Enum):
    """ジョブの受付から配信・通知の完了までの実行状態を表す。
    保存文字列との変換と、自動処理を終了する状態の判定を提供する。
    状態名の検証を担い、実際の遷移条件はExecutionとRepositoryが管理する。"""
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    RETRY = "RETRY"
    NOTIFYING = "NOTIFYING"
    SENDING = "SENDING"
    DELIVERED = "DELIVERED"
    DETAILS_SENDING = "DETAILS_SENDING"  # Read legacy two-message jobs without resending.
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"
    EXPIRED = "EXPIRED"
    SKIPPED = "SKIPPED"

    @property
    def is_terminal(self) -> bool:
        return self in {
            self.SUCCESS,
            self.FAILED,
            self.UNKNOWN,
            self.EXPIRED,
            self.SKIPPED,
        }

    def __str__(self) -> str:
        return self.value
