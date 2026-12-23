"""有効なタイマーから定時実行するコマンドのジョブを投入する。"""
from collections.abc import Callable
from datetime import timedelta, timezone
import hashlib
import logging
import time

from application.dto.command_execution_dto import ScheduledMessage
from application.dto.command_scheduler_usecase_dto import CommandSchedulerUseCaseInput, CommandSchedulerUseCaseOutput
from domain.value_objects.schedule_slot import ScheduleSlot
from ports.gatcha_scheduler import ActiveTimers
from ports.job_queue import JobQueue

JST = timezone(timedelta(hours=9))
LOGGER = logging.getLogger(__name__)


class CommandSchedulerUseCase:
    """許可されたタイマーの投稿ジョブを定時に投入する。"""

    def __init__(self, *, timers: ActiveTimers, queue: JobQueue, guild_ids: frozenset[str],
                 clock: Callable[[], float] = time.time) -> None:
        """タイマー取得・投入先・許可サーバーと現在時刻の取得処理を受け取る。"""
        self.timers = timers
        self.queue = queue
        self.guild_ids = frozenset(guild_ids)
        self.clock = clock

    def execute(self, request: CommandSchedulerUseCaseInput) -> CommandSchedulerUseCaseOutput:
        """予定時刻に一致する有効なタイマーを選んで投稿ジョブを投入する。"""
        # 予定時刻から5分以内の実行だけを受け付ける。
        stamp = request.scheduled_at
        scheduled_at = int(stamp.timestamp())
        now = int(self.clock())
        if now < scheduled_at or now > scheduled_at + 300:
            LOGGER.info("Scheduled posting completed outside the execution window",
                        extra={
                            "scheduled_at": scheduled_at,
                            "queued_count": 0,
                            "result": "outside_window",
                        })
            return CommandSchedulerUseCaseOutput(queued=0, result="outside_window")
        # 予定時刻をJSTの曜日・時刻枠へ変換する。
        local = stamp.astimezone(JST)
        slot = ScheduleSlot(day=local.weekday(), hour=local.hour)
        queued = 0
        for timer in self.timers.list_active():
            # 許可ギルドかつ対象枠に一致する有効なタイマーを選ぶ。
            if not timer.active or timer.guild_id not in self.guild_ids or slot not in timer.slots:
                continue
            if timer.channel_id is None or timer.source_guild_id is None:
                raise ValueError("Active timer must have destination and source")
            # 同じ投稿先・予定時刻で重複排除できるジョブを作る。
            job_id = hashlib.sha256(f"{timer.guild_id}#{scheduled_at}".encode()).hexdigest()[:24]
            job: ScheduledMessage = {
                "kind": "scheduled",
                "id": job_id,
                "action": {
                    "command": "gatcha",
                    "sub_command": "auto",
                },
                "guild_id": timer.guild_id,
                "channel_id": timer.channel_id,
                "source_guild_id": timer.source_guild_id,
                "timestamp": scheduled_at * 1000,
                "created_at": scheduled_at,
                "deadline": scheduled_at + 300,
                "timer_version": timer.version,
            }
            try:
                # SQSへ投入し、失敗時は成功済み件数と対象を記録する。
                self.queue.enqueue(job)
            except Exception:
                LOGGER.exception("Scheduled command enqueue failed", extra={
                    "scheduled_at": scheduled_at,
                    "queued_count": queued,
                    "channel_id": timer.channel_id,
                })
                raise
            queued += 1
        # 投入件数を記録し、対象なしも正常な結果として返す。
        LOGGER.info("Scheduled posting completed", extra={
            "scheduled_at": scheduled_at,
            "queued_count": queued,
            "result": "queued" if queued else "no_targets",
        })
        return CommandSchedulerUseCaseOutput(queued=queued)
