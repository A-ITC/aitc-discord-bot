"""有効なタイマーから、毎正時の自動投稿ジョブを生成して投入する。"""
from collections.abc import Callable
from datetime import timedelta, timezone
import hashlib
import time
import logging
from application.support.diagnostics import emit, elapsed_ms, job_fields, log_context, logger, set_context

from application.dto.command_worker_dto import ScheduledMessage
from application.dto.gatcha_scheduler_dto import GatchaSchedulerInput, GatchaSchedulerOutput
from domain.value_objects.schedule_slot import ScheduleSlot
from ports.gatcha_scheduler import ActiveTimers
from ports.job_queue import JobQueue

JST = timezone(timedelta(hours=9))
LOGGER = logger(__name__)


class GatchaSchedulerUseCase:
    def __init__(self, *, timers: ActiveTimers, queue: JobQueue, guild_ids: frozenset[str],
                 clock: Callable[[], float] = time.time):
        self.timers = timers
        self.queue = queue
        self.guild_ids = frozenset(guild_ids)
        self.clock = clock

    def execute(self, request: GatchaSchedulerInput) -> GatchaSchedulerOutput:
        started = time.perf_counter()
        with log_context(scheduled_at=int(request.scheduled_at.timestamp()), queued_count=0, stage="schedule_window"):
            emit(LOGGER, logging.INFO, "scheduler_started")
            try:
                result = self._execute(request)
            except Exception as error:
                emit(LOGGER, logging.ERROR, "scheduler_failed", error=error, reason_code="internal_error",
                     duration_ms=elapsed_ms(started))
                raise
            reason = result.result if result.result != "queued" else "queued" if result.queued else "no_targets"
            emit(LOGGER, logging.INFO, "scheduler_completed", reason_code=reason,
                 queued_count=result.queued, duration_ms=elapsed_ms(started))
            return result

    def _execute(self, request):
        stamp = request.scheduled_at
        scheduled_at = int(stamp.timestamp())
        now = int(self.clock())
        if now < scheduled_at or now > scheduled_at + 300:
            return GatchaSchedulerOutput(queued=0, result="outside_window")
        local = stamp.astimezone(JST)
        slot = ScheduleSlot(day=local.weekday(), hour=local.hour)
        queued = 0
        set_context(stage="timer_scan")
        for timer in self.timers.list_active():
            if not timer.active or timer.guild_id not in self.guild_ids or slot not in timer.slots:
                continue
            if timer.channel_id is None or timer.source_guild_id is None:
                raise ValueError("Active timer must have destination and source")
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
            with log_context(**job_fields(job), stage="enqueue", queued_count=queued):
                try:
                    self.queue.enqueue(job)
                except Exception as error:
                    emit(LOGGER, logging.ERROR, "scheduler_enqueue_failed", error=error,
                         reason_code="enqueue_unknown")
                    raise
                queued += 1
                emit(LOGGER, logging.INFO, "scheduler_job_queued", stage="queued", queued_count=queued)
            set_context(queued_count=queued)
        return GatchaSchedulerOutput(queued=queued)
