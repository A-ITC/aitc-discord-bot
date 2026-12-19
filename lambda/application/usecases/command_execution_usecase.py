"""コマンドの受付から最終返信までを同じ呼び出しで管理する。"""
from collections.abc import Callable
import logging
import time

from application.dto.command_request import CommandRequest, CommandResult
from application.services.command_executor import CommandExecutor
from application.support.time_budget import TimeBudget
from domain.errors import Retryable
from ports.command_history import CommandHistory
from ports.interaction_responder import InteractionResponder

LOGGER = logging.getLogger(__name__)


class CommandExecutionUseCase:
    """コマンドの仮応答・受付・実行・再試行・最終返信を一括して管理する。"""
    def __init__(self, *, history: Callable[[], CommandHistory], executor: Callable[[], CommandExecutor],
                 responder: InteractionResponder, remaining_millis: Callable[[], int] | None = None,
                 budget_factory: Callable[..., TimeBudget] = TimeBudget,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        """履歴・実行処理・応答先と、残時間・時間予算・待機処理を受け取る。"""
        self.history = history
        self.executor = executor
        self.responder = responder
        self.remaining_millis = remaining_millis
        self.budget_factory = budget_factory
        self.sleep = sleep

    def execute(self, request: CommandRequest) -> CommandResult:
        # 返信先と、公開範囲に応じた仮応答を用意する。
        job = request.message
        target = {name: job[name] for name in ("id", "application_id", "token")}
        acknowledgement = {"type": 5}
        if not request.public_reply:
            acknowledgement["data"] = {"flags": 64}
        # AWS依存を解決する前に仮応答を完了する。
        newly_acknowledged = self.responder.acknowledge(target, acknowledgement)
        history = None
        try:
            # 履歴を遅延取得し、同じInteractionの受付を一度だけ保存する。
            history = self.history()
            history.receive(request.identity)
        except Exception as error:
            # 受付失敗を記録し、既存の処理を保護できる場合だけ通知する。
            LOGGER.error("Command receipt could not be saved", extra={
                "intake_status": "receipt_failed", "exception_type": type(error).__name__})
            notify = newly_acknowledged
            if history is not None:
                try:
                    notify = history.record_intake_failure(request.identity, retry=False,
                        result="intake_failure") and notify
                except Exception:
                    notify = False
                    LOGGER.error("Command intake failure could not be saved")
            if notify:
                try:
                    # 仮応答済みの元返信を受付失敗の案内へ置き換える。
                    self.responder.reply(target, {
                        "content": "受付処理に失敗しました。時間をおいて再実行してください。",
                        "allowed_mentions": {"parse": []},
                    }, timeout=2)
                except Exception:
                    LOGGER.error("Command intake error notification failed")
            return CommandResult(job["id"], "receipt_failed", newly_acknowledged)

        try:
            # 共通実行処理と、通常処理・再試行で共有する時間予算を用意する。
            service = self.executor()
            budget = self.budget_factory(seconds=15, remaining_millis=self.remaining_millis)
            for attempt in range(3):
                try:
                    # 同じ履歴と実行権を使い、完了した操作の再適用を防ぐ。
                    with budget.activate():
                        service.execute(request.command, retry_unexpected=False)
                    return CommandResult(job["id"], "completed", newly_acknowledged)
                except Retryable as error:
                    # 再試行の待機時間が残り予算に収まるかを確認する。
                    LOGGER.warning("Command execution needs a retry", extra={
                        "interaction_id": job["id"], "attempt": attempt + 1})
                    delay = max(0.25 * (2 ** attempt), error.retry_after or 0)
                    if error.retry_after is not None:
                        # 429の待機時間を守れない場合は、その場での再試行を止める。
                        if attempt == 2 or budget.deadline - budget.clock() < delay + 0.1:
                            LOGGER.error("Rate limit exceeds local retry window; manual recovery is required",
                                         extra={"interaction_id": job["id"]})
                            return CommandResult(job["id"], "incomplete", newly_acknowledged)
                    if attempt == 2 or budget.timeout(delay + 0.1) < delay + 0.1:
                        break
                    self.sleep(delay)
        except Retryable:
            # 通常の時間予算が尽きたら、予約時間での終了処理へ進む。
            pass
        except Exception as error:
            # 操作や保存の成否が不明な障害は、再適用せず手動調査へ回す。
            LOGGER.error("Command execution requires manual review", extra={
                "interaction_id": job["id"], "exception_type": type(error).__name__})
            return CommandResult(job["id"], "incomplete", newly_acknowledged)

        try:
            # 予約時間で安全な失敗通知を試み、通知待ちは保存済み結果だけを送る。
            with self.budget_factory(seconds=5, remaining_millis=self.remaining_millis,
                                     reserve_seconds=2).activate():
                service.execute(request.command, exhausted=True, retry_unexpected=False)
            return CommandResult(job["id"], "completed", newly_acknowledged)
        except Exception as error:
            # 終了処理も完了しなければ、未完了履歴を残して調査を促す。
            LOGGER.error("Command remains incomplete; manual recovery is required", extra={
                "interaction_id": job["id"], "exception_type": type(error).__name__})
            return CommandResult(job["id"], "incomplete", newly_acknowledged)
