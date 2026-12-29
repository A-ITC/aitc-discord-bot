"""定時コマンドのSchedulerイベントを受け付けるLambda境界。"""

from __future__ import annotations

import logging
import os
import time

from typing import Any

from adapters import aws_runtime as runtime
from adapters.inbound.scheduler.event_mapper import scheduled_timestamp
from application.dto.command_scheduler_usecase_dto import CommandSchedulerUseCaseInput
from composition import scheduler_usecase

LOGGER = logging.getLogger(__name__)


def lambda_handler(event: dict[str, Any], context: object) -> dict[str, int | str]:
    """Schedulerイベントを解析し、自動投稿ジョブを投入する。"""
    try:
        # 1. 登録元サーバー ID と Web プロフィール URL の設定を検証する。
        runtime.settings()
        # 2. 予定時刻を日時へ変換し、正時判定とジョブ投入をUseCaseへ委ねる。
        request = CommandSchedulerUseCaseInput(
            scheduled_timestamp(event.get("scheduled_time"))
        )
        result = scheduler_usecase(
            os.environ["ALLOWED_GUILD_IDS"].split(","), clock=time.time
        ).execute(request)
    except Exception:
        # 初期化・入力解析・投入処理の失敗は例外を記録して再送出し、再試行に委ねる。
        LOGGER.exception("Scheduled posting failed")
        raise
    # 3. 投入件数を返す。実行窓の外なら、投入しなかった理由も応答へ含める。
    response = {"queued": result.queued}
    if result.result != "queued":
        response["result"] = result.result
    return response
