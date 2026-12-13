"""Retry result notifications independently of already applied business operations."""
from domain.errors import Retryable, UnknownDelivery
import time
from ports.interaction_responder import InteractionResponder
from ports.execution import NotificationExecution
from application.dto.reply_target import reply_target


class ResultNotifier:
    """保存済みの操作結果をDiscordの元メッセージへ通知する。
    通知本文と最終状態を履歴から読み、通知成功後に状態を確定する。
    編集結果が不明な場合も通知だけを再試行し、管理操作は再適用しない。"""
    def __init__(self, responder: InteractionResponder, *, clock=time.time):
        self.responder = responder
        self.clock = clock

    def send(self, job, execution: NotificationExecution):
        record = execution.read()
        if record is None or record.notification_text is None or record.completion_status is None:
            raise ValueError("Incomplete notification state")
        if self.clock() > min(job["created_at"] + 890, job["timestamp"] // 1000 + 890):
            execution.abandon_notification()
            return
        try:
            self.responder.reply(reply_target(job), {
                "content": record.notification_text,
                "allowed_mentions": {"parse": []},
            })
        except UnknownDelivery:
            # Editing the same original message with the same text is idempotent.
            raise Retryable("notification_result_unknown") from None
        execution.complete_notification(record.completion_status)
