"""1件のコマンドを選択し、実行権・履歴・業務操作・通知を調整する。"""
from collections.abc import Callable
import logging
import time

from application.dto.command_execution_dto import (
    CommandContext, CommandExecutionInput, CommandExecutionOutput, ExecutionPlan,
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

LOGGER = logging.getLogger(__name__)


class CommandExecutionUseCase:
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

    def execute(self, request: CommandExecutionInput, *, exhausted=False,
                retry_unexpected=True) -> CommandExecutionOutput:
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
        execution = self.execution_for(history_identity(job))
        retry_required = True
        try:
            self._process(plan, execution, failure, exhausted=exhausted,
                          retry_unexpected=retry_unexpected)
            retry_required = False
        finally:
            if request.job["kind"] == "scheduled":
                self._log_scheduled_outcome(execution, retry_required=retry_required)
            if plan.posting and job["action"]["sub_command"] == "draw":
                record = execution.read()
                if record is not None:
                    values = {"status": record.status}
                    if record.lease_until is not None:
                        values["leaseUntil"] = record.lease_until
                    if record.result is not None:
                        values["result"] = record.result
                    self.command_history.update_pending(execution.identity,
                        after_delivery=isinstance(record, GatchaHistory) and record.posted_message_id is not None, **values)
        return CommandExecutionOutput(job_id=job["id"])

    @staticmethod
    def _log_scheduled_outcome(execution, *, retry_required):
        # Observing the saved result must not change acknowledgement or recovery.
        try:
            record = execution.read()
        except Exception:
            LOGGER.exception("Scheduled command outcome could not be read")
            return
        if record is None:
            LOGGER.warning("Scheduled command outcome is unavailable")
            return
        reason = record.result
        if reason is None:
            reason = "completed" if record.status == Status.SUCCESS else (
                "retry_requested" if retry_required else None)
        level = (logging.ERROR if record.status == Status.UNKNOWN else
                 logging.INFO if record.status.is_terminal else logging.WARNING)
        LOGGER.log(level, "Scheduled command processing ended", extra={
            "business_status": record.status.value, "reason": reason, "retry_required": retry_required,
        })

    @staticmethod
    def _no_operation(execution):
        return None

    def _process(self, plan: ExecutionPlan, execution: CommandExecution, failure, *,
                 exhausted=False, retry_unexpected=True):
        job = plan.job
        now = int(self.clock())
        record = execution.read()
        if record is not None:
            if record.status.is_terminal:
                if record.status == Status.UNKNOWN:
                    LOGGER.error("Delivery result remains unknown; manual review is required",
                                 extra={"business_status": "UNKNOWN", "reason": record.result})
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
                reason = ("worker_interrupted_during_details_send" if record.status == Status.DETAILS_SENDING
                          else "worker_interrupted_during_send")
                execution.unknown(reason)
                LOGGER.error("Send lease expired; delivery result is unknown and requires manual review",
                             extra={"business_status": "UNKNOWN", "reason": reason})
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
            if exhausted:
                raise InvalidCommand("処理を完了できませんでした。時間をおいて再実行してください。")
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
            LOGGER.exception("Discord delivery result is unknown; manual review is required",
                             extra={"business_status": "UNKNOWN"})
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
                LOGGER.info("Command was rejected", exc_info=True, extra={"business_status": "FAILED"})
                text = str(error)
            else:
                LOGGER.exception("External operation was rejected",
                                 extra={"business_status": "FAILED", "reason": error.reason.value})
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
                if exhausted:
                    result = "retry_exhausted"
                if isinstance(error, UnsupportedCommand):
                    result = "unsupported_command"
                execution.begin_notification(text, Status.FAILED, result=result)
                self.notifier.send(job, execution)
        except Exception:
            current = execution.read()
            if current is not None and current.status == Status.SENDING:
                execution.unknown("storage_or_worker_failure_after_send_started")
                LOGGER.exception("Failure after send started; delivery result is unknown and requires manual review",
                                 extra={"business_status": "UNKNOWN"})
                return
            if current is not None and current.status == Status.RUNNING:
                if retry_unexpected:
                    execution.retry()
                else:
                    execution.unknown("operation_or_storage_outcome_unknown")
            raise

    def _finish_delivery(self, job, execution: CommandExecution):
        if job["action"]["sub_command"] == "auto":
            execution.complete_delivery()
            return
        record = execution.read()
        if not isinstance(record, GatchaHistory) or record.posted_message_id is None:
            raise ValueError("Incomplete delivery state")
        execution.complete_delivery()
