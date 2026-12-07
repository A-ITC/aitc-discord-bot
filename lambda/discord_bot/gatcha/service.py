"""Coordinate execution state; delivery, management and notification are collaborators."""
import logging
import time

from .errors import ExternalOperationRejected, InvalidCommand, Retryable, UnknownDelivery
from .jobs import HistoryIdentity, Job, decode_job, is_posting
from .valueobjects.history_status import HistoryStatus as Status

LOGGER = logging.getLogger("discord_bot.gatcha")


class Service:
    """ジョブの実行状態を読み、配信・管理操作・結果通知を調整する。
    処理権と期限を確認し、再受信時は保存状態に応じた処理から再開する。
    公開送信の重複を避け、通知待ちでは業務操作を再適用しない。"""
    def __init__(self, *, execution_for, delivery, management, notifier, command_history, clock=time.time):
        self.execution_for, self.delivery, self.management = execution_for, delivery, management
        self.notifier, self.command_history, self.clock = notifier, command_history, clock

    def process(self, job: Job):
        job = decode_job(job)
        execution = self.execution_for(HistoryIdentity.from_job(job))
        try:
            self._process(job, execution)
        finally:
            if job["action"]["sub_command"] == "draw":
                record = execution.read()
                if record is not None:
                    values = {"status": record.status}
                    if record.lease_until is not None:
                        values["leaseUntil"] = record.lease_until
                    if record.result is not None:
                        values["result"] = record.result
                    self.command_history.update_pending(execution.identity,
                        after_delivery=record.posted_message_id is not None, **values)

    def _process(self, job, execution):
        now = int(self.clock())
        record = execution.read()
        if record is not None:
            if record.status.is_terminal:
                return
            if record.status == Status.NOTIFYING:
                self.notifier.send(job, execution)
                return
            if record.status == Status.DELIVERED:
                self._finish_delivery(job, execution)
                return
            if record.status in (Status.SENDING, Status.DETAILS_SENDING):
                if record.lease_until is None:
                    raise ValueError("Sending history must have a lease")
                if now <= record.lease_until:
                    raise Retryable("delivery_in_progress")
                execution.unknown("worker_interrupted_during_details_send" if record.status == Status.DETAILS_SENDING
                                  else "worker_interrupted_during_send")
                return
        if execution.claim(now) is None:
            current = execution.read()
            if current is None or not current.status.is_terminal:
                raise Retryable("job_busy")
            return
        if now > job["deadline"]:
            execution.expire()
            return
        try:
            if is_posting(job):
                self.delivery.deliver(job, execution)
                current = execution.read()
                if current is not None and current.status == Status.DELIVERED:
                    self._finish_delivery(job, execution)
            else:
                text = self.management.execute(job)
                execution.begin_notification(text, Status.SUCCESS, result="completed")
                self.notifier.send(job, execution)
        except UnknownDelivery:
            execution.unknown("discord_delivery_unknown")
            LOGGER.error("gatcha job=%s result=UNKNOWN", job["id"])
        except Retryable:
            current = execution.read()
            if current is not None and current.status in (Status.RUNNING, Status.SENDING):
                execution.retry()
            raise
        except (ExternalOperationRejected, InvalidCommand) as error:
            current = execution.read()
            if current is not None and current.status == Status.NOTIFYING:
                raise
            if isinstance(error, InvalidCommand):
                text = str(error)
            else:
                status, code = getattr(error, "status", None), getattr(error, "code", None)
                LOGGER.error("gatcha job=%s exception_type=%s discord_status=%s discord_code=%s",
                             job["id"], type(error).__name__, status, code)
                text = {
                    401: "Botの認証に失敗しました。管理者はBot Tokenの設定を確認してください。",
                    403: "Discordの権限・チャンネル設定を確認してください。",
                    404: "Discordの対象チャンネル・メッセージが見つかりません。設定を確認してください。",
                    400: "Discordが送信内容を受け付けませんでした。管理者はBotの送信形式とエラーログを確認してください。",
                }.get(status, "Discord APIの処理に失敗しました。管理者はエラーログを確認してください。")
            if job["action"]["sub_command"] == "auto":
                execution.fail_automatic()
            else:
                execution.begin_notification(text, Status.FAILED, result="not_delivered")
                self.notifier.send(job, execution)
        except Exception:
            current = execution.read()
            if current is not None and current.status == Status.SENDING:
                execution.unknown("storage_or_worker_failure_after_send_started")
                LOGGER.error("gatcha job=%s result=UNKNOWN", job["id"])
                return
            if current is not None and current.status == Status.RUNNING:
                execution.retry()
            raise

    def _finish_delivery(self, job, execution):
        if job["action"]["sub_command"] == "auto":
            execution.complete_delivery()
            return
        record = execution.read()
        result_url = f"https://discord.com/channels/{job['guild_id']}/{job['channel_id']}/{record.posted_message_id}"
        execution.begin_notification(f"ガチャ結果を投稿しました。\n{result_url}", Status.SUCCESS, result="completed")
        self.notifier.send(job, execution)
