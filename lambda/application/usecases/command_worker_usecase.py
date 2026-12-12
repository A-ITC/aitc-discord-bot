"""1件のコマンドを選択し、実行権・履歴・業務操作・通知を調整する。"""
from collections.abc import Callable
import logging
import time

from application.dto.command_worker_dto import (
    CommandContext, CommandWorkerInput, CommandWorkerOutput, ExecutionPlan,
)
from application.errors import (
    ExternalOperationRejected, InvalidCommand, Retryable, UnknownDelivery, UnsupportedCommand,
)
from application.mappers.history_identity_mapper import execution_job, history_identity
from domain.value_objects.history_identity import HistoryIdentity
from domain.value_objects.history_status import HistoryStatus as Status
from ports.command_history import CommandHistory
from ports.command_worker import CommandDispatcher, Execution, ResultNotifier, WorkDelivery

LOGGER = logging.getLogger(__name__)


class CommandWorkerUseCase:
    """入力の形式検証は受信境界、引数・権限の意味の検証はStrategyの責務。"""

    def __init__(self, *, execution_for: Callable[[HistoryIdentity], Execution],
                 delivery: WorkDelivery, dispatcher: CommandDispatcher,
                 notifier: ResultNotifier, command_history: CommandHistory,
                 clock: Callable[[], float] = time.time):
        self.execution_for = execution_for
        self.delivery = delivery
        self.dispatcher = dispatcher
        self.notifier = notifier
        self.command_history = command_history
        self.clock = clock

    def execute(self, request: CommandWorkerInput) -> CommandWorkerOutput:
        job = request.job
        failure = request.failure
        if failure is not None:
            plan = ExecutionPlan(execution_job(job), self._no_operation)
        elif job.get("kind") == "command":
            try:
                plan = self.dispatcher.execute(CommandContext(job, request.command, message_menu=request.message_menu))
            except InvalidCommand as error:
                failure = error
                plan = ExecutionPlan(execution_job(job), self._no_operation)
        elif job["action"]["sub_command"] == "auto":
            plan = ExecutionPlan(job, lambda execution: self.delivery.deliver(job, execution), posting=True)
        else:
            # 旧ジョブも受信境界で同じフラットなコマンドへ変換済み。
            try:
                plan = self.dispatcher.execute(CommandContext({}, request.command, legacy_job=job))
            except InvalidCommand as error:
                failure = error
                plan = ExecutionPlan(job, self._no_operation)
        job = plan.job
        execution = self.execution_for(history_identity(job))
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
        return CommandWorkerOutput(job_id=job["id"])

    @staticmethod
    def _no_operation(execution):
        return None

    def _process(self, plan, execution, failure):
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
            LOGGER.error("worker job=%s result=UNKNOWN", job["id"])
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
                LOGGER.error("worker job=%s exception_type=%s discord_status=%s discord_code=%s",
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
                LOGGER.error("worker job=%s result=UNKNOWN", job["id"])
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
