"""Coordinate execution state; delivery, management and notification are collaborators."""
import logging
import time

from ..gatcha.errors import ExternalOperationRejected, InvalidCommand, Retryable, UnknownDelivery
from ..gatcha.jobs import Job, decode_job
from .identity import HistoryIdentity
from .messages import CommandMessage, decode_message, execution_job
from .context import CommandContext, ExecutionPlan
from .dispatcher import UnsupportedCommand
from ..gatcha.valueobjects.history_status import HistoryStatus as Status

LOGGER = logging.getLogger("discord_bot.gatcha")


class Service:
    """ジョブの実行状態を読み、配信・管理操作・結果通知を調整する。
    処理権と期限を確認し、再受信時は保存状態に応じた処理から再開する。
    公開送信の重複を避け、通知待ちでは業務操作を再適用しない。"""
    def __init__(self, *, execution_for, delivery, dispatcher, notifier, command_history, clock=time.time):
        self.execution_for, self.delivery, self.dispatcher = execution_for, delivery, dispatcher
        self.notifier, self.command_history, self.clock = notifier, command_history, clock

    def process(self, job: Job | CommandMessage):
        failure = None
        if isinstance(job, dict) and job.get("kind") != "scheduled" and ("kind" in job or "version" in job):
            message = decode_message(job)
            try:
                plan = self.dispatcher.execute(CommandContext(message, message["data"]))
            except InvalidCommand as error:
                failure = error
                # Validation failures use only command history, even for malformed draw.
                plan = ExecutionPlan(execution_job(message), lambda _: None)
        else:
            job = decode_job(job)
            if job["action"]["sub_command"] == "auto":
                plan = ExecutionPlan(job, lambda execution: self.delivery.deliver(job, execution), posting=True)
            else:
                # Only the compatibility boundary interprets the former flat action.
                path = job["action"]["sub_command"].split()
                node = {"type": 1, "name": path[-1]}
                if len(path) == 2:
                    node = {"type": 2, "name": path[0], "options": [node]}
                data = {"type": 1, "name": "gatcha", "options": [node]}
                try:
                    plan = self.dispatcher.execute(CommandContext({}, data, legacy_job=job))
                except InvalidCommand as error:
                    failure = error
                    plan = ExecutionPlan(job, lambda _: None)
        job = plan.job
        execution = self.execution_for(HistoryIdentity.from_job(job))
        try:
            self._process(plan, execution, failure)
        finally:
            if plan.posting and job["action"]["sub_command"] == "draw":
                record = execution.read()
                if record is not None:
                    values = {"status": record.status}
                    if record.lease_until is not None:
                        values["leaseUntil"] = record.lease_until
                    if record.result is not None:
                        values["result"] = record.result
                    self.command_history.update_pending(execution.identity,
                        after_delivery=record.posted_message_id is not None, **values)

    def _process(self, plan, execution, failure=None):
        job = plan.job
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
            if plan.posting and job["action"]["sub_command"] == "auto":
                execution.expire()
            else:
                execution.begin_notification("処理期限を過ぎたため実行できませんでした。時間をおいて再実行してください。",
                    Status.EXPIRED, result="deadline_exceeded")
                self.notifier.send(job, execution)
            return
        try:
            if failure is not None:
                raise failure
            text = plan.run(execution)
            if plan.posting:
                current = execution.read()
                if current is not None and current.status == Status.DELIVERED:
                    self._finish_delivery(job, execution)
            else:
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
            if plan.posting and job["action"]["sub_command"] == "auto":
                execution.fail_automatic()
            else:
                result = "invalid_command" if isinstance(error, InvalidCommand) else "not_delivered"
                if isinstance(error, UnsupportedCommand):
                    result = "unsupported_command"
                execution.begin_notification(text, Status.FAILED, result=result)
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
