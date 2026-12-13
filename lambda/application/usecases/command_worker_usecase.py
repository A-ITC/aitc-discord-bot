"""1件のコマンドを選択し、実行権・履歴・業務操作・通知を調整する。"""
from collections.abc import Callable
import logging
import time
from application.support.diagnostics import (
    emit, elapsed_ms, job_fields, log_context, logger, reason_code, set_context,
)

from application.dto.command_worker_dto import (
    CommandContext, CommandWorkerInput, CommandWorkerOutput, ExecutionPlan,
)
from application.errors import (
    ExternalOperationRejected, InvalidCommand, Retryable, UnknownDelivery, UnsupportedCommand,
)
from application.mappers.history_identity_mapper import execution_job, history_identity
from domain.value_objects.history_identity import HistoryIdentity
from domain.entities.gatcha_history import GatchaHistory
from domain.value_objects.history_status import HistoryStatus as Status
from ports.command_history import CommandHistory
from ports.command_worker import CommandDispatcher, ResultNotifier, WorkDelivery
from ports.execution import CommandExecution
from domain.errors import RejectionReason

LOGGER = logger(__name__)


class CommandWorkerUseCase:
    """入力の形式検証は受信境界、引数・権限の意味の検証はStrategyの責務。"""

    def __init__(self, *, execution_for: Callable[[HistoryIdentity], CommandExecution],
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
        started = time.perf_counter()
        with log_context(**job_fields(request.job, request.action), stage="planning", retry_scope="business"):
            emit(LOGGER, logging.INFO, "worker_started")
            try:
                return self._execute(request)
            except Exception as error:
                reason = reason_code(error, "internal_error")
                emit(LOGGER, logging.WARNING if isinstance(error, Retryable) or reason == "aws_throttled" else logging.ERROR,
                     "worker_retry", error=error, reason_code=reason,
                     processing_status="retry", duration_ms=elapsed_ms(started))
                raise

    def _execute(self, request: CommandWorkerInput) -> CommandWorkerOutput:
        job = request.job
        if job.get("kind") not in ("command", "scheduled"):
            raise ValueError("Unsupported worker message")
        failure = request.failure
        if job["kind"] == "command" and request.action is None:
            raise ValueError("Command input requires a normalized action")
        if job["kind"] == "command" and failure is None and request.command is None:
            raise ValueError("Command input requires a normalized command or a failure")
        if failure is not None:
            plan = ExecutionPlan(execution_job(job, request.action), self._no_operation)
        elif job.get("kind") == "command":
            try:
                plan = self.dispatcher.execute(CommandContext(job, request.command, request.action,
                                                             message_menu=request.message_menu))
            except InvalidCommand as error:
                failure = error
                plan = ExecutionPlan(execution_job(job, request.action), self._no_operation)
        elif job["kind"] == "scheduled":
            plan = ExecutionPlan(job, lambda execution: self.delivery.deliver(job, execution), posting=True)
        job = plan.job
        set_context(**job_fields(job), stage="execution_init")
        execution = self.execution_for(history_identity(job))
        try:
            self._process(plan, execution, failure)
        finally:
            if plan.posting and job["action"]["sub_command"] == "draw":
                try:
                    record = execution.read()
                    if record is not None:
                        values = {"status": record.status}
                        if record.lease_until is not None:
                            values["leaseUntil"] = record.lease_until
                        if record.result is not None:
                            values["result"] = record.result
                        self.command_history.update_pending(execution.identity,
                            after_delivery=isinstance(record, GatchaHistory) and record.posted_message_id is not None, **values)
                except Exception:
                    set_context(stage="command_history")
                    raise
        return CommandWorkerOutput(job_id=job["id"])

    @staticmethod
    def _no_operation(execution):
        return None

    def _process(self, plan: ExecutionPlan, execution: CommandExecution, failure):
        job = plan.job
        now = int(self.clock())
        set_context(stage="history_read")
        record = execution.read()
        if record is not None:
            if record.status.is_terminal:
                self._log_terminal(record)
                return
            if record.status == Status.NOTIFYING:
                set_context(stage="notification", retry_scope="notification")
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
                self._unknown(execution, "worker_interrupted_during_details_send" if record.status == Status.DETAILS_SENDING
                              else "worker_interrupted_during_send")
                return
        set_context(stage="claim")
        if execution.claim(now) is None:
            current = execution.read()
            if current is None or not current.status.is_terminal:
                raise Retryable("job_busy")
            self._log_terminal(current)
            return
        if now > job["deadline"]:
            emit(LOGGER, logging.INFO, "business_result", business_status="EXPIRED", reason_code="deadline_exceeded")
            if plan.posting and job["action"]["sub_command"] == "auto":
                execution.expire()
            else:
                execution.begin_notification("処理期限を過ぎたため実行できませんでした。時間をおいて再実行してください。",
                    Status.EXPIRED, result="deadline_exceeded")
                set_context(stage="notification", retry_scope="notification")
                self.notifier.send(job, execution)
            return
        try:
            set_context(stage="business", retry_scope="business")
            if failure is not None:
                raise failure
            text = plan.run(execution)
            if plan.posting:
                current = execution.read()
                if current is not None and current.status == Status.DELIVERED:
                    self._finish_delivery(job, execution)
            else:
                execution.begin_notification(text, Status.SUCCESS, result="completed")
                set_context(stage="notification", retry_scope="notification")
                self.notifier.send(job, execution)
        except UnknownDelivery as error:
            self._unknown(execution, "discord_delivery_unknown", error)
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
                emit(LOGGER, logging.INFO, "business_result", business_status="FAILED",
                     reason_code="unsupported_command" if isinstance(error, UnsupportedCommand) else "invalid_command")
            else:
                emit(LOGGER, logging.ERROR, "business_result", error=error, business_status="FAILED",
                     reason_code=error.reason.value)
                text = {
                    RejectionReason.AUTHENTICATION_FAILED: "Botの認証に失敗しました。管理者はBot Tokenの設定を確認してください。",
                    RejectionReason.ACCESS_DENIED: "Discordの権限・チャンネル設定を確認してください。",
                    RejectionReason.NOT_FOUND: "Discordの対象チャンネル・メッセージが見つかりません。設定を確認してください。",
                    RejectionReason.INVALID_REQUEST: "Discordが送信内容を受け付けませんでした。管理者はBotの送信形式とエラーログを確認してください。",
                }.get(error.reason, "Discord APIの処理に失敗しました。管理者はエラーログを確認してください。")
            if plan.posting and job["action"]["sub_command"] == "auto":
                execution.fail_automatic()
            else:
                result = "invalid_command" if isinstance(error, InvalidCommand) else "not_delivered"
                if isinstance(error, UnsupportedCommand):
                    result = "unsupported_command"
                execution.begin_notification(text, Status.FAILED, result=result)
                set_context(stage="notification", retry_scope="notification")
                self.notifier.send(job, execution)
        except Exception as error:
            current = execution.read()
            if current is not None and current.status == Status.SENDING:
                self._unknown(execution, "storage_or_worker_failure_after_send_started", error)
                return
            if current is not None and current.status == Status.RUNNING:
                execution.retry()
            raise

    @staticmethod
    def _log_terminal(record):
        emit(LOGGER, logging.ERROR if record.status == Status.UNKNOWN else logging.INFO,
             "worker_terminal", status=record.status.value, business_status=record.status.value,
             reason_code=reason_code_from_record(record), manual_review=record.status == Status.UNKNOWN)

    @staticmethod
    def _unknown(execution, reason, error=None):
        execution.unknown(reason)
        emit(LOGGER, logging.ERROR, "business_result", error=error, business_status="UNKNOWN",
             status="UNKNOWN", reason_code=reason, manual_review=True)

    def _finish_delivery(self, job, execution: CommandExecution):
        if job["action"]["sub_command"] == "auto":
            execution.complete_delivery()
            return
        record = execution.read()
        if not isinstance(record, GatchaHistory) or record.posted_message_id is None:
            raise ValueError("Incomplete delivery state")
        result_url = f"https://discord.com/channels/{job['guild_id']}/{job['channel_id']}/{record.posted_message_id}"
        execution.begin_notification(f"ガチャ結果を投稿しました。\n{result_url}", Status.SUCCESS, result="completed")
        set_context(stage="notification", retry_scope="notification")
        self.notifier.send(job, execution)


def reason_code_from_record(record):
    # Persisted results are not arbitrary log strings either.
    from application.support.diagnostics import REASONS
    return record.result if isinstance(record.result, str) and record.result in REASONS else "terminal"
