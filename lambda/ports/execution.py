"""実行状態の契約を、通知・配信・ワーカーの利用側ごとに定義する。"""

from typing import Protocol

from domain.entities.job_history import JobHistory
from domain.value_objects.history_identity import HistoryIdentity
from domain.value_objects.history_status import HistoryStatus


class NotificationExecution(Protocol):
    """結果通知に必要な履歴の参照と通知後の状態更新を担う。"""

    def read(self) -> JobHistory | None:
        """ジョブの実行履歴を取得し、履歴がなければNoneを返す。"""
        ...

    def complete_notification(self, status: HistoryStatus) -> None:
        """通知が完了したジョブを指定された状態で確定する。"""
        ...

    def abandon_notification(self) -> None:
        """期限切れの通知を打ち切り、保存済みの処理結果を確定する。"""
        ...


class DeliveryExecution(Protocol):
    """作品の配信開始から完了までの状態と配信を見送った理由を記録する。"""

    def skip(self, reason: str) -> None:
        """配信を見送った理由を履歴に記録する。"""
        ...

    def expire(self) -> None:
        """実行期限を過ぎたジョブを期限切れにする。"""
        ...

    def sending(
        self, *, source_channel_id: str, message_id: str, source_url: str
    ) -> None:
        """元投稿のチャンネルID・メッセージID・URLを記録し、送信中にする。"""
        ...

    def prepare_again(self) -> None:
        """次の作品を準備するために送信中から実行中へ戻す。"""
        ...

    def delivered(
        self, *, posted_message_id: str, posted_timestamp_ms: int, posted_at: str
    ) -> None:
        """投稿先のメッセージIDと投稿日時を記録し、配信済みにする。"""
        ...


class CommandExecution(NotificationExecution, DeliveryExecution, Protocol):
    """コマンドの処理権を取得し、実行・配信・通知の状態を管理する。"""

    identity: HistoryIdentity

    def claim(self, now: int) -> JobHistory | None:
        """指定時刻を基準に処理権を取得し、取得できなければNoneを返す。"""
        ...

    def retry(self) -> None:
        """ジョブを再試行待ちに戻す。"""
        ...

    def start_announcement(self) -> None:
        """お知らせの送信を開始する。"""
        ...

    def announcement_delivered(self, posted_message_id: str) -> None:
        """お知らせのDiscordメッセージIDを記録する。"""
        ...

    def unknown(self, reason: str) -> None:
        """送信結果が不明であることとその理由を履歴に記録する。"""
        ...

    def complete_delivery(self) -> None:
        """配信済みの履歴を成功状態に確定する。"""
        ...

    def fail_automatic(self, result: str = "not_delivered") -> None:
        """自動投稿の失敗理由を履歴に記録する。"""
        ...

    def begin_notification(
        self, text: str, status: HistoryStatus, *, result: str
    ) -> None:
        """通知本文と処理結果を保存し、ジョブを通知待ちにする。"""
        ...
