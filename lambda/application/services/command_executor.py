"""1件のコマンドを選択し、実行権・履歴・業務操作・通知を調整する。"""

from __future__ import annotations

from collections.abc import Callable
import logging
import time

from application.dto.command_execution_dto import (
    CommandContext,
    CommandExecutionInput,
    CommandExecutionOutput,
    ExecutionPlan,
)
from domain.errors import (
    ExternalOperationRejected,
    InvalidCommand,
    RejectionReason,
    Retryable,
    UnknownDelivery,
    UnsupportedCommand,
)
from application.mappers.history_identity_mapper import execution_job, history_identity
from domain.value_objects.history_identity import HistoryIdentity
from domain.entities.announcement_history import AnnouncementHistory
from domain.entities.gatcha_history import GatchaHistory
from domain.value_objects.history_status import HistoryStatus as Status
from ports.command_history import CommandHistory
from ports.command_worker import CommandDispatcher, ResultNotifier, WorkDelivery
from ports.execution import CommandExecution

LOGGER = logging.getLogger(__name__)


class CommandExecutor:
    """受付ユースケースとSQSワーカーで共有する、履歴・実行・通知の調整処理。"""

    def __init__(
        self,
        *,
        execution_for: Callable[[HistoryIdentity], CommandExecution],
        delivery: WorkDelivery,
        dispatcher: CommandDispatcher,
        notifier: ResultNotifier,
        command_history: CommandHistory,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """コマンド実行に必要な依存関係を保持する。"""
        self.execution_for = execution_for
        self.delivery = delivery
        self.dispatcher = dispatcher
        self.notifier = notifier
        self.command_history = command_history
        self.clock = clock

    def execute(
        self,
        request: CommandExecutionInput,
        *,
        exhausted: bool = False,
        retry_unexpected: bool = True,
    ) -> CommandExecutionOutput:
        # ジョブ種別と、共通実行に必要な正規化済み入力を確認する。
        """検証済みの入力に従って処理を実行する。"""
        job = request.job
        if job.get("kind") not in ("command", "scheduled", "announcement"):
            raise ValueError("Unsupported worker message")
        failure = request.failure
        if job["kind"] == "command" and request.action is None:
            raise ValueError("Command input requires a normalized action")
        if job["kind"] == "command" and failure is None and request.command is None:
            raise ValueError("Command input requires a normalized command or a failure")
        # 入力拒否・利用者コマンド・定時投稿に応じて実行計画を作る。
        if failure is not None:
            plan = ExecutionPlan(execution_job(job, request.action), self._no_operation)
        elif job.get("kind") == "command":
            try:
                plan = self.dispatcher.execute(
                    CommandContext(
                        job,
                        request.command,
                        request.action,
                        message_menu=request.message_menu,
                        actor=request.actor,
                    )
                )
            except InvalidCommand as error:
                failure = error
                plan = ExecutionPlan(
                    execution_job(job, request.action), self._no_operation
                )
        elif job["kind"] == "scheduled":
            plan = ExecutionPlan(
                job,
                lambda execution: self.delivery.deliver(job, execution),
                posting=True,
                automatic=True,
            )
        else:
            plan = self.dispatcher.scheduled_post(job)
        # 対象の履歴に結び付く実行状態を取得し、計画を処理する。
        job = plan.job
        execution = self.execution_for(history_identity(job))
        retry_required = True
        try:
            self._process(
                plan,
                execution,
                failure,
                exhausted=exhausted,
                retry_unexpected=retry_unexpected,
            )
            retry_required = False
        finally:
            # 定時投稿の結果を記録し、手動投稿の状態をコマンド履歴へ反映する。
            if plan.automatic:
                self._log_scheduled_outcome(execution, retry_required=retry_required)
            if (
                plan.posting
                and not plan.automatic
                and (
                    job["action"]["sub_command"] == "draw"
                    or execution.identity.announcement_type is not None
                )
            ):
                record = execution.read()
                if record is not None:
                    values = {"status": record.status}
                    if record.lease_until is not None:
                        values["leaseUntil"] = record.lease_until
                    if record.result is not None:
                        values["result"] = record.result
                    self.command_history.update_pending(
                        execution.identity,
                        after_delivery=isinstance(
                            record, (GatchaHistory, AnnouncementHistory)
                        )
                        and record.posted_message_id is not None,
                        **values,
                    )
        return CommandExecutionOutput(job_id=job["id"])

    @staticmethod
    def _log_scheduled_outcome(
        execution: CommandExecution, *, retry_required: bool
    ) -> None:
        # 結果の観測失敗で、元の処理結果や再試行判断を変えない。
        """定時投稿の保存済み結果と再試行要否を記録する。"""
        try:
            record = execution.read()
        except Exception:
            LOGGER.exception("Scheduled command outcome could not be read")
            return
        if record is None:
            LOGGER.warning("Scheduled command outcome is unavailable")
            return
        # 保存済みの状態と今回の再試行要否から、ログの理由・レベルを決める。
        reason = record.result
        if reason is None:
            reason = (
                "completed"
                if record.status == Status.SUCCESS
                else ("retry_requested" if retry_required else None)
            )
        level = (
            logging.ERROR
            if record.status == Status.UNKNOWN
            else logging.INFO
            if record.status.is_terminal
            else logging.WARNING
        )
        LOGGER.log(
            level,
            "Scheduled command processing ended",
            extra={
                "business_status": record.status.value,
                "reason": reason,
                "retry_required": retry_required,
            },
        )

    @staticmethod
    def _no_operation(execution: CommandExecution) -> None:
        # 入力拒否の計画では、業務操作を行わず失敗通知へ進む。
        """入力拒否時に業務操作を行わず終了する。"""
        return None

    def _process(
        self,
        plan: ExecutionPlan,
        execution: CommandExecution,
        failure: InvalidCommand | None,
        *,
        exhausted: bool = False,
        retry_unexpected: bool = True,
    ) -> None:
        # 現在の履歴を読み、再開または新規実行の可否を判定する。
        """履歴状態に応じて操作と通知を実行する。"""
        job = plan.job
        now = int(self.clock())
        record = execution.read()
        if record is not None:
            if record.status.is_terminal:
                # 完了済み・成否不明の操作は繰り返さない。
                if record.status == Status.UNKNOWN:
                    LOGGER.error(
                        "Delivery result remains unknown; manual review is required",
                        extra={"business_status": "UNKNOWN", "reason": record.result},
                    )
                return
            if record.status == Status.NOTIFYING:
                # 業務操作を再実行せず、保存済み結果の通知だけを再開する。
                self.notifier.send(job, execution)
                return
            if record.status == Status.DELIVERED:
                # 配信済みなら、Discordへ再送せず履歴確定だけを行う。
                self._finish_delivery(plan, execution)
                return
            if record.status in (Status.SENDING, Status.DETAILS_SENDING):
                # 送信中の実行を保護し、中断後は成否不明として再送を止める。
                if record.lease_until is None:
                    raise ValueError("Sending history must have a lease")
                if now <= record.lease_until:
                    raise Retryable("delivery_in_progress")
                reason = (
                    "worker_interrupted_during_details_send"
                    if record.status == Status.DETAILS_SENDING
                    else "worker_interrupted_during_send"
                )
                self._unknown_delivery(plan, execution, reason)
                LOGGER.error(
                    "Send lease expired; delivery result is unknown and requires manual review",
                    extra={"business_status": "UNKNOWN", "reason": reason},
                )
                return
        # 条件付きで実行権を取得し、他の呼び出しとの二重実行を防ぐ。
        if execution.claim(now) is None:
            current = execution.read()
            if current is None or not current.status.is_terminal:
                raise Retryable("job_busy")
            return
        # 実行期限切れは業務操作に進まず、必要に応じて期限切れを通知する。
        if now > job["deadline"]:
            if plan.automatic:
                execution.expire()
            else:
                execution.begin_notification(
                    "処理期限を過ぎたため実行できませんでした。時間をおいて再実行してください。",
                    Status.EXPIRED,
                    result="deadline_exceeded",
                )
                self.notifier.send(job, execution)
            return
        try:
            # 予算切れ・入力拒否を先に処理し、実行可能な計画だけを動かす。
            if exhausted:
                raise InvalidCommand(
                    "処理を完了できませんでした。時間をおいて再実行してください。"
                )
            if failure is not None:
                raise failure
            text = plan.run(execution)
            # 配信は履歴を確定し、それ以外は操作結果を保存して通知する。
            if plan.posting:
                current = execution.read()
                if current is not None and current.status == Status.DELIVERED:
                    self._finish_delivery(plan, execution)
            else:
                execution.begin_notification(text, Status.SUCCESS, result="completed")
                self.notifier.send(job, execution)
        except UnknownDelivery:
            # Discordへの送信成否が不明なら、UNKNOWNで再送を防ぐ。
            self._unknown_delivery(plan, execution, "discord_delivery_unknown")
            LOGGER.exception(
                "Discord delivery result is unknown; manual review is required",
                extra={"business_status": "UNKNOWN"},
            )
        except Retryable:
            # 安全に再開できる状態だけを再試行待ちへ戻す。
            current = execution.read()
            if current is not None and current.status in (
                Status.RUNNING,
                Status.SENDING,
            ):
                execution.retry()
            raise
        except (ExternalOperationRejected, InvalidCommand) as error:
            # 通知待ちの結果を保護し、確定した拒否理由を案内文へ変換する。
            current = execution.read()
            if current is not None and current.status == Status.NOTIFYING:
                raise
            if isinstance(error, InvalidCommand):
                LOGGER.info(
                    "Command was rejected",
                    exc_info=True,
                    extra={"business_status": "FAILED"},
                )
                text = str(error)
            else:
                LOGGER.exception(
                    "External operation was rejected",
                    extra={"business_status": "FAILED", "reason": error.reason.value},
                )
                text = {
                    RejectionReason.AUTHENTICATION_FAILED: "Botの認証に失敗しました。管理者はBot Tokenの設定を確認してください。",
                    RejectionReason.ACCESS_DENIED: "Discordの権限・チャンネル設定を確認してください。",
                    RejectionReason.NOT_FOUND: "Discordの対象チャンネル・メッセージが見つかりません。設定を確認してください。",
                    RejectionReason.INVALID_REQUEST: "Discordが送信内容を受け付けませんでした。管理者はBotの送信形式とエラーログを確認してください。",
                }.get(
                    error.reason,
                    "Discord APIの処理に失敗しました。管理者はエラーログを確認してください。",
                )
            # 自動投稿は失敗を確定し、利用者コマンドは元返信へ理由を通知する。
            if plan.automatic:
                execution.fail_automatic()
            else:
                result = (
                    "invalid_command"
                    if isinstance(error, InvalidCommand)
                    else "not_delivered"
                )
                if exhausted:
                    result = "retry_exhausted"
                if isinstance(error, UnsupportedCommand):
                    result = "unsupported_command"
                execution.begin_notification(text, Status.FAILED, result=result)
                self.notifier.send(job, execution)
        except Exception:
            # 予期しない障害は、送信状態と呼び出し元の再試行方針に従って保護する。
            current = execution.read()
            if current is not None and current.status == Status.SENDING:
                self._unknown_delivery(
                    plan, execution, "storage_or_worker_failure_after_send_started"
                )
                LOGGER.exception(
                    "Failure after send started; delivery result is unknown and requires manual review",
                    extra={"business_status": "UNKNOWN"},
                )
                return
            if current is not None and current.status == Status.RUNNING:
                if retry_unexpected:
                    execution.retry()
                else:
                    execution.unknown("operation_or_storage_outcome_unknown")
            raise

    def _finish_delivery(
        self, plan: ExecutionPlan, execution: CommandExecution
    ) -> None:
        # 自動投稿は配信完了をそのまま確定する。
        """配信済みの内容を確認して履歴を確定する。"""
        if plan.automatic:
            execution.complete_delivery()
            return
        # 手動投稿は保存済みのメッセージIDを使い、Discordへ再投稿しない。
        record = execution.read()
        if (
            isinstance(record, AnnouncementHistory)
            and record.posted_message_id is not None
        ):
            url = f"https://discord.com/channels/{record.guild_id}/{record.channel_id}/{record.posted_message_id}"
            execution.begin_notification(
                f"投稿しました。\n{url}", Status.SUCCESS, result="completed"
            )
            self.notifier.send(plan.job, execution)
            return
        if not isinstance(record, GatchaHistory) or record.posted_message_id is None:
            raise ValueError("Incomplete delivery state")
        execution.complete_delivery()

    def _unknown_delivery(
        self, plan: ExecutionPlan, execution: CommandExecution, reason: str
    ) -> None:
        """送信結果を不明として扱い、手動のお知らせでは実行者にも案内する。"""
        if not plan.automatic and execution.identity.announcement_type is not None:
            execution.begin_notification(
                "投稿結果を確認できませんでした。実行したチャンネルを確認してください。",
                Status.UNKNOWN,
                result=reason,
            )
            self.notifier.send(plan.job, execution)
        else:
            execution.unknown(reason)
