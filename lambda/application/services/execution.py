"""Own execution transitions; persistence enforces their preconditions atomically."""
from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass
from ports.history_store import HistoryStore

from domain.errors import Retryable
from domain.value_objects.history_identity import HistoryIdentity
from domain.value_objects.history_status import HistoryStatus as Status
from domain.entities.job_history import JobHistory

if TYPE_CHECKING:
    from collections.abc import Iterable


@dataclass(frozen=True)
class Execution:
    """一つのジョブに対する、意味を持つ実行状態の変更を提供する。
    送信開始・配信完了・通知待ちなど、許可する直前状態を指定する。
    実際の競合判定と原子的な更新は注入された履歴ストアへ委ねる。"""
    store: HistoryStore
    identity: HistoryIdentity

    def read(self):
        return self.store.find_by_job(self.identity)

    def claim(self, now: int):
        """指定時刻を基準に処理権を取得する。"""
        return self.store.claim(self.identity, now)

    def _change(self, allowed: Iterable[Status], status: Status, **values: object):
        """許可された直前状態から履歴を変更する。"""
        if not self.store.transition(self.identity, from_states=allowed, status=status, **values):
            raise Retryable("execution_state_changed")

    def expire(self):
        # Claim first: an expired duplicate must not alter a worker's active lease.
        self._change((Status.RUNNING,), Status.EXPIRED, result="deadline_exceeded")

    def skip(self, reason: str):
        """処理を見送った理由を履歴へ保存する。"""
        self._change((Status.RUNNING,), Status.SKIPPED, result=reason)

    def retry(self):
        self._change((Status.RUNNING, Status.SENDING), Status.RETRY)

    def unknown(self, reason: str):
        """送信結果が不明であることを履歴へ保存する。"""
        self._change((Status.RUNNING, Status.SENDING, Status.DETAILS_SENDING), Status.UNKNOWN, result=reason)

    def sending(self, *, source_channel_id: str, message_id: str, source_url: str):
        """送信対象を記録して送信中へ変更する。"""
        self._change((Status.RUNNING,), Status.SENDING, source_channel_id=source_channel_id,
                     message_id=message_id, source_url=source_url)

    def prepare_again(self):
        self._change((Status.SENDING,), Status.RUNNING)

    def delivered(self, *, posted_message_id: str, posted_timestamp_ms: int, posted_at: str):
        """投稿先の識別情報を記録して配信済みにする。"""
        self._change((Status.SENDING,), Status.DELIVERED, posted_message_id=posted_message_id,
                     posted_timestamp_ms=posted_timestamp_ms, posted_at=posted_at)

    def complete_delivery(self):
        self.store.complete_delivery(self.identity)

    def begin_notification(self, text: str, status: Status, *, result: str):
        """処理結果を保存して通知待ちにする。"""
        if status not in (Status.SUCCESS, Status.FAILED, Status.EXPIRED):
            raise ValueError("Invalid notification completion state")
        self._change((Status.RUNNING, Status.SENDING, Status.DELIVERED), Status.NOTIFYING,
                     notification_text=text, completion_status=status.value, result=result)

    def complete_notification(self, status: Status):
        """通知後の完了状態を確定する。"""
        self._change((Status.NOTIFYING,), status)

    def abandon_notification(self):
        record = self.read()
        # Keep the actual business outcome when the callback token has expired.
        self._change((Status.NOTIFYING,), record.completion_status, result="notification_expired")

    def fail_automatic(self, result: str = "not_delivered"):
        """自動投稿の失敗理由を保存する。"""
        self._change((Status.RUNNING, Status.SENDING, Status.DELIVERED), Status.FAILED, result=result)
