"""Select, prepare and publish works using independently injected collaborators."""
from __future__ import annotations
from typing import TYPE_CHECKING

from datetime import datetime, timezone
import time

from application.support.time_budget import TimeBudget
from domain.services.gatcha_rules import candidates, choose
from domain.errors import InvalidCommand, TooLarge, WorkUnavailable
from ports.gatcha import SourceStore, WorkStore, TimerStore, WorkPublisher
from ports.delivery import DeliveryHistory, DeliveryLocks
from ports.execution import DeliveryExecution
from application.services.work_preparer import WorkPreparer
from application.dto.command_execution_dto import ExecutionJob, ScheduledMessageBody

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence
    from domain.entities.work import Work


class DeliveryService:
    """作品の抽選から公開送信と配信履歴の確定までを調整する。
    候補の除外・設定の再確認・配信ロック・時間予算を管理する。
    投稿内容の準備と状態遷移は、注入された協力オブジェクトへ委ねる。"""
    def __init__(
        self,
        *,
        sources: SourceStore,
        works: WorkStore,
        timers: TimerStore,
        history: DeliveryHistory,
        locks: DeliveryLocks,
        preparer: WorkPreparer,
        publisher: WorkPublisher,
        guild_ids: Collection[str],
        clock: Callable[[], float] = time.time,
        choose_work: Callable[[Sequence[Work]], Work] = choose,
        budget_factory: Callable[[], TimeBudget] = TimeBudget,
    ):
        """処理に必要な依存関係と設定を保持する。"""
        self.sources, self.works, self.timers = sources, works, timers
        self.history, self.locks = history, locks
        self.preparer, self.publisher = preparer, publisher
        self.guild_ids, self.clock = guild_ids, clock
        self.choose_work, self.budget_factory = choose_work, budget_factory

    def timer_matches(self, job: ScheduledMessageBody):
        timer = self.timers.find_by_guild(job["guild_id"])
        return (timer is not None and timer.active and timer.version == job["timer_version"]
                and timer.channel_id == job["channel_id"] and timer.source_guild_id == job["source_guild_id"])

    def deliver(self, job: ExecutionJob | ScheduledMessageBody, execution: DeliveryExecution):
        automatic = job["action"]["sub_command"] == "auto"
        mode = "AUTO" if automatic else "MANUAL"
        guild, source, job_id = job["guild_id"], job["source_guild_id"], job["id"]
        if guild not in self.guild_ids:
            execution.skip("guild_not_allowed")
            return
        if automatic and not self.timer_matches(job):
            execution.skip("timer_changed")
            return
        # Includes catalogue/history queries and every candidate, not only downloads.
        budget = self.budget_factory()
        self.locks.acquire(guild, source, mode, job_id, int(self.clock()))
        try:
            with budget.activate():
                channels = {c.channel_id for c in self.sources.list_active(source)}
                works = [work for channel in sorted(channels) for work in self.works.list_by_channel(source, channel)]
                recent = [item.message_id for item in self.history.list_recent_successes(guild, source, mode)
                          if item.message_id is not None]
                skipped = set()
                while True:
                    budget.check()
                    choices = candidates(works, channels, recent, skipped)
                    if not choices:
                        raise InvalidCommand("現在配信できる登録作品がありません。")
                    work = self.choose_work(choices)
                    try:
                        prepared = self.preparer.prepare(work, source, budget)
                    except WorkUnavailable as error:
                        if error.deleted:
                            self.works.disable(source, work.channel_id, work.message_id)
                            works.remove(work)
                        skipped.add(work.message_id)
                        continue
                    except TooLarge:
                        skipped.add(work.message_id)
                        continue
                    if prepared is None:
                        skipped.add(work.message_id)
                        continue
                    channel = self.sources.find_by_id(source, work.channel_id)
                    current = self.works.find_by_id(source, work.channel_id, work.message_id)
                    if channel is None or not channel.active or current is None or not current.active:
                        skipped.add(work.message_id)
                        continue
                    if automatic and not self.timer_matches(job):
                        execution.skip("timer_changed")
                        return
                    if int(self.clock()) > job["deadline"]:
                        execution.expire()
                        return
                    budget.check()
                    execution.sending(source_channel_id=prepared.source_channel_id, message_id=prepared.message_id,
                                      source_url=prepared.original_url)
                    try:
                        publish = self.publisher.post if automatic else self.publisher.reply
                        sent = publish(job, prepared.payload, prepared.files)
                    except WorkUnavailable as error:
                        execution.prepare_again()
                        if error.deleted:
                            self.works.disable(source, work.channel_id, work.message_id)
                            works.remove(work)
                        skipped.add(work.message_id)
                        continue
                    except TooLarge:
                        execution.prepare_again()
                        skipped.add(work.message_id)
                        continue
                    posted_at = self.clock()
                    execution.delivered(posted_message_id=sent.id, posted_timestamp_ms=int(posted_at * 1000),
                        posted_at=datetime.fromtimestamp(posted_at, timezone.utc).isoformat())
                    return
        finally:
            self.locks.release(guild, source, mode, job_id)
