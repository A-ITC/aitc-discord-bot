"""Retry result notifications independently of already applied business operations."""

from __future__ import annotations
from typing import TYPE_CHECKING

from domain.errors import Retryable, UnknownDelivery
import logging
import time
from ports.interaction_responder import InteractionResponder
from ports.execution import NotificationExecution
from application.dto.reply_target import reply_target
from domain.value_objects.history_status import HistoryStatus as Status

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from typing import Any
    from application.dto.command_execution_dto import ExecutionJob, ScheduledMessageBody

LOGGER = logging.getLogger(__name__)


class ResultNotifier:
    """保存済みの操作結果をDiscordの元メッセージへ通知する。
    保存済みの本文を使い、必要なコマンドだけ表示変換と画像添付を行う。
    編集結果が不明な場合も通知だけを再試行し、管理操作は再適用しない。"""

    def __init__(
        self,
        responder: InteractionResponder,
        *,
        renderers: Mapping[str, Callable[[str], tuple[dict, Sequence[dict[str, Any]]]]]
        | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """処理に必要な依存関係と設定を保持する。"""
        self.responder = responder
        self.renderers = renderers or {}
        self.clock = clock

    def send(
        self, job: ExecutionJob | ScheduledMessageBody, execution: NotificationExecution
    ) -> None:
        """保存済みの処理結果を返信先へ通知する。"""
        record = execution.read()
        if (
            record is None
            or record.notification_text is None
            or record.completion_status is None
        ):
            raise ValueError("Incomplete notification state")
        if self.clock() > min(job["created_at"] + 890, job["timestamp"] // 1000 + 890):
            execution.abandon_notification()
            LOGGER.warning(
                "Result notification expired; notification will not be retried",
                extra={"business_status": record.completion_status.value},
            )
            return
        try:
            renderer = (
                self.renderers.get(job["action"]["command"])
                if record.completion_status == Status.SUCCESS
                else None
            )
            if renderer is not None:
                payload, files = renderer(record.notification_text)
                self.responder.reply(reply_target(job), payload, files=files)
            else:
                self.responder.reply(
                    reply_target(job),
                    {
                        "content": record.notification_text,
                        "allowed_mentions": {"parse": []},
                    },
                )
        except UnknownDelivery:
            # Retry the original-message edit with the saved text.
            LOGGER.warning(
                "Result notification outcome is unknown; only the notification will be retried",
                exc_info=True,
                extra={"business_status": record.completion_status.value},
            )
            raise Retryable("notification_result_unknown") from None
        except Retryable:
            LOGGER.warning(
                "Result notification failed; only the notification will be retried",
                exc_info=True,
                extra={"business_status": record.completion_status.value},
            )
            raise
        except Exception:
            LOGGER.exception(
                "Result notification failed",
                extra={"business_status": record.completion_status.value},
            )
            raise
        execution.complete_notification(record.completion_status)
        LOGGER.info(
            "Result notification completed",
            extra={"business_status": record.completion_status.value},
        )
