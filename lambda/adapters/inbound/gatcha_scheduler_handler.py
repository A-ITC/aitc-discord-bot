"""Thin Lambda boundary for hourly Scheduler events."""
import os
import time
import logging
from application.support.diagnostics import emit, elapsed_ms, log_context, logger, set_context
from adapters import aws_runtime as runtime
from adapters.inbound.scheduler.event_mapper import scheduled_timestamp
from application.dto.gatcha_scheduler_dto import GatchaSchedulerInput
from composition import scheduler_usecase

LOGGER = logger("discord_bot.scheduler")


def lambda_handler(event, context):
    """Schedulerの予定時刻を解析し、自動投稿ジョブの投入処理を呼び出す。"""
    started = time.perf_counter()
    with log_context(inherit=False, request_id=getattr(context, "aws_request_id", None), stage="initialization"):
        try:
            return _handle(event)
        except Exception as error:
            emit(LOGGER, logging.ERROR, "scheduler_invocation_failed", error=error,
                 reason_code="internal_error", duration_ms=elapsed_ms(started))
            # Scheduler must still retry; the runtime must not print the original exception message.
            raise RuntimeError("scheduler_invocation_failed") from None


def _handle(event):
    # 1. 登録元サーバー ID と Web プロフィール URL の設定を検証する。
    runtime.settings()
    # 2. タイマー取得用の Repository 群と、ジョブ送信用の SQS クライアントを取得する。
    repositories, queue, _ = runtime.aws()
    # 3. Scheduler の予定時刻を、タイムゾーン付きの毎正時として解析して入力 DTO を作る。
    set_context(stage="schedule_validation")
    request = GatchaSchedulerInput(scheduled_timestamp(event.get("scheduled_time")))
    set_context(stage="schedule_execution", scheduled_at=int(request.scheduled_at.timestamp()))
    # 4. 許可サーバーと時計を渡し、実行窓・タイマーを照合して該当する自動投稿ジョブを投入する。
    result = scheduler_usecase(repositories, queue, os.environ["ALLOWED_GUILD_IDS"].split(","),
                               clock=time.time).execute(request)
    # 5. 投入件数を返す。実行窓の外なら、投入しなかった理由も応答へ含める。
    response = {"queued": result.queued}
    if result.result != "queued":
        response["result"] = result.result
    return response
