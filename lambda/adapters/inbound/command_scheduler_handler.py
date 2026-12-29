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
from domain.value_objects.announcement_type import AnnouncementSchedule

LOGGER = logging.getLogger(__name__)


def lambda_handler(event: dict[str, Any], context: object) -> dict[str, int | str]:
    """Schedulerイベントを解析し、自動投稿ジョブを投入する。"""
    try:
        if "announcement" not in event:
            runtime.settings()
        scheduled_at = scheduled_timestamp(event.get("scheduled_time"))
        usecase = scheduler_usecase(
            os.environ["ALLOWED_GUILD_IDS"].split(","), clock=time.time
        )
        if "announcement" in event:
            # 月替わりと周年のイベントは、ガチャのタイマーに依存せず処理する。
            schedule = AnnouncementSchedule(event["announcement"])
            channel_id = os.environ.get("ANNOUNCEMENT_CHANNEL_ID")
            if not channel_id:
                return {
                    "queued": 0,
                    "result": "disabled",
                }
            result = usecase.enqueue_announcement(
                schedule=schedule,
                scheduled_at=scheduled_at,
                guild_id=os.environ["AITC_GUILD_ID"],
                channel_id=channel_id,
            )
        else:
            result = usecase.execute(CommandSchedulerUseCaseInput(scheduled_at))
    except Exception:
        # 初期化・入力解析・投入処理の失敗は例外を記録して再送出し、再試行に委ねる。
        LOGGER.exception("Scheduled posting failed")
        raise
    # 3. 投入件数を返す。実行窓の外なら、投入しなかった理由も応答へ含める。
    response = {"queued": result.queued}
    if result.result != "queued":
        response["result"] = result.result
    return response
