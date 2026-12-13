"""Retry result notifications independently of already applied business operations."""
from domain.errors import Retryable, UnknownDelivery
import time
import logging
from application.support.diagnostics import emit, elapsed_ms, job_fields, log_context, logger, reason_code
from ports.interaction_responder import InteractionResponder
from ports.execution import NotificationExecution
from application.dto.reply_target import reply_target

LOGGER = logger(__name__)


class ResultNotifier:
    """保存済みの操作結果をDiscordの元メッセージへ通知する。
    通知本文と最終状態を履歴から読み、通知成功後に状態を確定する。
    編集結果が不明な場合も通知だけを再試行し、管理操作は再適用しない。"""
    def __init__(self, responder: InteractionResponder, *, clock=time.time):
        self.responder = responder
        self.clock = clock

    def send(self, job, execution: NotificationExecution):
        with log_context(**job_fields(job), stage="notification", retry_scope="notification"):
            return self._send(job, execution)

    def _send(self, job, execution):
        started = time.perf_counter()
        record = execution.read()
        if record is None or record.notification_text is None or record.completion_status is None:
            raise ValueError("Incomplete notification state")
        if self.clock() > min(job["created_at"] + 890, job["timestamp"] // 1000 + 890):
            execution.abandon_notification()
            emit(LOGGER, logging.WARNING, "notification_abandoned", notification_status="expired",
                 business_status=record.completion_status.value, reason_code="notification_expired",
                 duration_ms=elapsed_ms(started))
            return
        emit(LOGGER, logging.INFO, "notification_started", business_status=record.completion_status.value)
        try:
            self.responder.reply(reply_target(job), {
                "content": record.notification_text,
                "allowed_mentions": {"parse": []},
            })
        except UnknownDelivery as error:
            # Editing the same original message with the same text is idempotent.
            emit(LOGGER, logging.WARNING, "notification_retry", error=error,
                 reason_code="notification_result_unknown", business_status=record.completion_status.value,
                 duration_ms=elapsed_ms(started))
            raise Retryable("notification_result_unknown") from None
        except Exception as error:
            emit(LOGGER, logging.WARNING if isinstance(error, Retryable) else logging.ERROR,
                 "notification_retry", error=error, reason_code=reason_code(error, "notification_failed"),
                 business_status=record.completion_status.value, duration_ms=elapsed_ms(started))
            raise
        execution.complete_notification(record.completion_status)
        emit(LOGGER, logging.INFO, "notification_completed", notification_status="sent",
             business_status=record.completion_status.value, duration_ms=elapsed_ms(started))
