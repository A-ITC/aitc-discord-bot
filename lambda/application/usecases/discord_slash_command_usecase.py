"""APPLICATION_COMMANDの受付から最終返信までを管理する。"""

from collections.abc import Callable
import logging
import time

from application.dto.command_request import CommandRequest
from application.dto.discord_slash_command_usecase_dto import (
    DiscordSlashCommandUseCaseInput,
    DiscordSlashCommandUseCaseOutput,
    MailCommandRequest,
)
from application.messages.discord_interaction_response import (
    EPHEMERAL,
    InteractionCallbackType,
)
from application.services.command_executor import CommandExecutor
from application.services.mail_command_service import MailCommandService
from application.support.time_budget import TimeBudget
from domain.errors import InvalidCommand, Retryable
from ports.command_history import CommandHistory
from ports.interaction_responder import InteractionResponder

LOGGER = logging.getLogger(__name__)


class DiscordSlashCommandUseCase:
    """通常コマンドとmailの受付・実行・返信を管理する。"""

    def __init__(
        self,
        *,
        history: Callable[[], CommandHistory],
        executor: Callable[[], CommandExecutor],
        responder: InteractionResponder,
        remaining_millis: Callable[[], int] | None = None,
        budget_factory: Callable[..., TimeBudget] = TimeBudget,
        sleep: Callable[[float], None] = time.sleep,
        mail_command: Callable[[], MailCommandService] | None = None,
    ) -> None:
        """履歴・実行処理・応答先と、残時間・時間予算・待機処理を受け取る。"""
        self.history = history
        self.executor = executor
        self.responder = responder
        self.remaining_millis = remaining_millis
        self.budget_factory = budget_factory
        self.sleep = sleep
        self.mail_command = mail_command

    def execute(
        self, request: DiscordSlashCommandUseCaseInput
    ) -> DiscordSlashCommandUseCaseOutput:
        """変換済みのコマンドを選び、応答から実行完了まで管理する。"""
        if isinstance(request.command, MailCommandRequest):
            return self._execute_mail(request.command)
        return self._execute_command(request.command)

    def _execute_command(
        self, request: CommandRequest
    ) -> DiscordSlashCommandUseCaseOutput:
        """通常コマンドの仮応答・履歴保存・再試行を管理する。"""
        # 返信先と、公開範囲に応じた仮応答を用意する。
        job = request.message
        target = {name: job[name] for name in ("id", "application_id", "token")}
        acknowledgement = {
            "type": InteractionCallbackType.DEFERRED_CHANNEL_MESSAGE_WITH_SOURCE.value,
        }
        if not request.public_reply:
            acknowledgement["data"] = {
                "flags": EPHEMERAL,
            }
        # AWS依存を解決する前に仮応答を完了する。
        newly_acknowledged = self.responder.acknowledge(target, acknowledgement)
        history = None
        try:
            # 履歴を遅延取得し、同じInteractionの受付を一度だけ保存する。
            history = self.history()
            history.receive(request.identity)
        except Exception as error:
            # 受付失敗を記録し、既存の処理を保護できる場合だけ通知する。
            LOGGER.error(
                "Command receipt could not be saved",
                extra={
                    "intake_status": "receipt_failed",
                    "exception_type": type(error).__name__,
                },
            )
            notify = newly_acknowledged
            if history is not None:
                try:
                    notify = (
                        history.record_intake_failure(
                            request.identity, retry=False, result="intake_failure"
                        )
                        and notify
                    )
                except Exception:
                    notify = False
                    LOGGER.error("Command intake failure could not be saved")
            if notify:
                try:
                    # 仮応答済みの元返信を受付失敗の案内へ置き換える。
                    self.responder.reply(
                        target,
                        {
                            "content": "受付処理に失敗しました。時間をおいて再実行してください。",
                            "allowed_mentions": {
                                "parse": [],
                            },
                        },
                        timeout=2,
                    )
                except Exception:
                    LOGGER.error("Command intake error notification failed")
            return DiscordSlashCommandUseCaseOutput(
                job["id"], "receipt_failed", newly_acknowledged
            )

        try:
            # 共通実行処理と、通常処理・再試行で共有する時間予算を用意する。
            service = self.executor()
            budget = self.budget_factory(
                seconds=15, remaining_millis=self.remaining_millis
            )
            for attempt in range(3):
                try:
                    # 同じ履歴と実行権を使い、完了した操作の再適用を防ぐ。
                    with budget.activate():
                        service.execute(request.command, retry_unexpected=False)
                    return DiscordSlashCommandUseCaseOutput(
                        job["id"], "completed", newly_acknowledged
                    )
                except Retryable as error:
                    # 再試行の待機時間が残り予算に収まるかを確認する。
                    LOGGER.warning(
                        "Command execution needs a retry",
                        extra={
                            "interaction_id": job["id"],
                            "attempt": attempt + 1,
                        },
                    )
                    delay = max(0.25 * (2**attempt), error.retry_after or 0)
                    if error.retry_after is not None:
                        # 429の待機時間を守れない場合は、その場での再試行を止める。
                        if (
                            attempt == 2
                            or budget.deadline - budget.clock() < delay + 0.1
                        ):
                            LOGGER.error(
                                "Rate limit exceeds local retry window; manual recovery is required",
                                extra={
                                    "interaction_id": job["id"],
                                },
                            )
                            return DiscordSlashCommandUseCaseOutput(
                                job["id"], "incomplete", newly_acknowledged
                            )
                    if attempt == 2 or budget.timeout(delay + 0.1) < delay + 0.1:
                        break
                    self.sleep(delay)
        except Retryable:
            # 通常の時間予算が尽きたら、予約時間での終了処理へ進む。
            pass
        except Exception as error:
            # 操作や保存の成否が不明な障害は、再適用せず手動調査へ回す。
            LOGGER.error(
                "Command execution requires manual review",
                extra={
                    "interaction_id": job["id"],
                    "exception_type": type(error).__name__,
                },
            )
            return DiscordSlashCommandUseCaseOutput(
                job["id"], "incomplete", newly_acknowledged
            )

        try:
            # 予約時間で安全な失敗通知を試み、通知待ちは保存済み結果だけを送る。
            with self.budget_factory(
                seconds=5, remaining_millis=self.remaining_millis, reserve_seconds=2
            ).activate():
                service.execute(request.command, exhausted=True, retry_unexpected=False)
            return DiscordSlashCommandUseCaseOutput(
                job["id"], "completed", newly_acknowledged
            )
        except Exception as error:
            # 終了処理も完了しなければ、未完了履歴を残して調査を促す。
            LOGGER.error(
                "Command remains incomplete; manual recovery is required",
                extra={
                    "interaction_id": job["id"],
                    "exception_type": type(error).__name__,
                },
            )
            return DiscordSlashCommandUseCaseOutput(
                job["id"], "incomplete", newly_acknowledged
            )

    def _execute_mail(
        self, request: MailCommandRequest
    ) -> DiscordSlashCommandUseCaseOutput:
        """mailのモーダル表示と本人限定の設定操作を管理する。"""
        job_id = request.target["id"]
        if request.open_modal:
            # モーダルを開く場合は仮応答を送らず、同期応答を返す。
            try:
                response = self.mail_command().open_modal(
                    request.user_id, request.guild_id, request.channel_id
                )
                return DiscordSlashCommandUseCaseOutput(
                    job_id, "modal_opened", response=response
                )
            except InvalidCommand as error:
                message = str(error)
            except Exception:
                LOGGER.error("Mail modal could not be opened")
                message = "問い合わせ先を確認できませんでした。時間をおいて再実行してください。"
            return DiscordSlashCommandUseCaseOutput(job_id, "rejected", message=message)

        # 設定操作は本人限定の仮応答を完了してから実行する。
        if not self.responder.acknowledge(
            request.target,
            {
                "type": InteractionCallbackType.DEFERRED_CHANNEL_MESSAGE_WITH_SOURCE.value,
                "data": {
                    "flags": EPHEMERAL,
                },
            },
        ):
            return DiscordSlashCommandUseCaseOutput(job_id, "already_acknowledged")
        try:
            if request.failure:
                raise InvalidCommand(request.failure)
            with self.budget_factory(
                seconds=15, remaining_millis=self.remaining_millis
            ).activate():
                result = self.mail_command().configure(
                    request.guild_id, request.roles, request.destination, job_id
                )
        except InvalidCommand as error:
            result = str(error)
        except ValueError:
            result = "送信先のサーバーIDとチャンネルIDを確認してください。"
        except Exception as error:
            LOGGER.error(
                "Mail processing could not complete",
                extra={
                    "exception_type": type(error).__name__,
                },
            )
            result = "問い合わせ先を設定できませんでした。送信先のIDとBotの権限を確認してください。"
        try:
            self.responder.reply(
                request.target,
                {
                    "content": result,
                    "allowed_mentions": {
                        "parse": [],
                    },
                },
                timeout=2,
            )
        except Exception:
            LOGGER.error("Mail result notification failed")
            return DiscordSlashCommandUseCaseOutput(job_id, "incomplete", True)
        return DiscordSlashCommandUseCaseOutput(job_id, "completed", True)
