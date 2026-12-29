"""コマンド履歴と配信履歴で共通の実行状態を定義する。"""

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
    # 旧形式の2通目の送信中に中断したジョブを再送しないよう、読み取り時に識別する。
    DETAILS_SENDING = "DETAILS_SENDING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"
    EXPIRED = "EXPIRED"
    SKIPPED = "SKIPPED"

    @property
    def is_terminal(self) -> bool:
        """ワーカーが処理を再開しない終端状態かを判定する。"""
        # 送信の成否が不明な場合は重複を避けるため終了する。
        # 配信済みのジョブは履歴の確定が残っているため、終端状態に含めない。
        return self in {
            self.SUCCESS,
            self.FAILED,
            self.UNKNOWN,
            self.EXPIRED,
            self.SKIPPED,
        }

    def __str__(self) -> str:
        """履歴に保存する状態名を返す。"""
        return self.value
