"""有効なタイマーから定時実行するコマンドのジョブを投入する。"""

from collections.abc import Callable
from datetime import datetime
import logging
import time

from application.messages.announcement_message import AnnouncementMessage
from application.messages.scheduled_message import (
    SCHEDULE_WINDOW_SECONDS,
    ScheduledMessage,
)
from application.dto.command_scheduler_usecase_dto import (
    CommandSchedulerUseCaseInput,
    CommandSchedulerUseCaseOutput,
)
from domain.services.gatcha_rules import scheduled_slot
from domain.value_objects.announcement_type import AnnouncementSchedule
from ports.gatcha_scheduler import ActiveTimers
from ports.job_queue import JobQueue

LOGGER = logging.getLogger(__name__)


class CommandSchedulerUseCase:
    """許可されたタイマーの投稿ジョブを定時に投入する。"""

    def __init__(
        self,
        *,
        timers: ActiveTimers,
        queue: JobQueue,
        guild_ids: frozenset[str],
        clock: Callable[[], float] = time.time,
    ) -> None:
        """タイマー取得・投入先・許可サーバーと現在時刻の取得処理を受け取る。"""
        self.timers = timers
        self.queue = queue
        self.guild_ids = frozenset(guild_ids)
        self.clock = clock

    def execute(
        self, request: CommandSchedulerUseCaseInput
    ) -> CommandSchedulerUseCaseOutput:
        """予定時刻に一致する有効なタイマーを選んで投稿ジョブを投入する。"""
        # 予定日時が正時であることを確認し、JSTの投稿枠を決める。
        slot = scheduled_slot(request.scheduled_at)

        # 予定時刻から5分以内の実行だけを受け付ける。
        scheduled_at = int(request.scheduled_at.timestamp())
        now = int(self.clock())
        if now < scheduled_at or now > scheduled_at + SCHEDULE_WINDOW_SECONDS:
            LOGGER.info(
                "Scheduled posting completed outside the execution window",
                extra={
                    "scheduled_at": scheduled_at,
                    "queued_count": 0,
                    "result": "outside_window",
                },
            )
            return CommandSchedulerUseCaseOutput(queued=0, result="outside_window")

        # 対象のタイマーを取得し、投稿ジョブを投入する。
        queued = 0
        for timer in self.timers.list_active():
            # 許可ギルドかつ対象枠に一致する有効なタイマーを選ぶ。
            if (
                not timer.active
                or timer.guild_id not in self.guild_ids
                or slot not in timer.slots
            ):
                continue
            if timer.channel_id is None or timer.source_guild_id is None:
                raise ValueError("Active timer must have destination and source")
            # 同じ投稿先・予定時刻で重複排除できるジョブを作る。
            job = ScheduledMessage.create(
                guild_id=timer.guild_id,
                channel_id=timer.channel_id,
                source_guild_id=timer.source_guild_id,
                scheduled_at=scheduled_at,
                timer_version=timer.version,
            )
            try:
                # SQSへ投入し、失敗時は成功済み件数と対象を記録する。
                self.queue.enqueue(job)
            except Exception:
                LOGGER.exception(
                    "Scheduled command enqueue failed",
                    extra={
                        "scheduled_at": scheduled_at,
                        "queued_count": queued,
                        "channel_id": timer.channel_id,
                    },
                )
                raise
            queued += 1
        # 投入件数を記録し、対象なしも正常な結果として返す。
        LOGGER.info(
            "Scheduled posting completed",
            extra={
                "scheduled_at": scheduled_at,
                "queued_count": queued,
                "result": "queued" if queued else "no_targets",
            },
        )
        return CommandSchedulerUseCaseOutput(queued=queued)

    def enqueue_announcement(
        self,
        *,
        schedule: AnnouncementSchedule,
        scheduled_at: datetime,
        guild_id: str,
        channel_id: str,
    ) -> CommandSchedulerUseCaseOutput:
        """予定に対応するお知らせを、期限内のときだけキューに投入する。"""
        if guild_id not in self.guild_ids:
            raise ValueError("Announcement guild must be allowed")
        post_type = schedule.post_type(scheduled_at)
        timestamp = int(scheduled_at.timestamp())
        if not timestamp <= int(self.clock()) <= timestamp + SCHEDULE_WINDOW_SECONDS:
            return CommandSchedulerUseCaseOutput(queued=0, result="outside_window")
        self.queue.enqueue(
            AnnouncementMessage(
                guild_id=guild_id,
                channel_id=channel_id,
                scheduled_at=timestamp,
                post_type=post_type,
            )
        )
        return CommandSchedulerUseCaseOutput(queued=1)
