"""Select, prepare and publish works using independently injected collaborators."""

from __future__ import annotations
from typing import TYPE_CHECKING

from datetime import datetime, timezone
import time

from application.support.time_budget import TimeBudget
from domain.services.gatcha_rules import choose
from domain.errors import TooLarge, WorkUnavailable
from ports.gatcha import SourceStore, WorkStore, TimerStore, WorkPublisher
from ports.delivery import DeliveryHistory, DeliveryLocks
from ports.execution import DeliveryExecution
from application.services.work_preparer import WorkPreparer
from application.services.work_selection_service import (
    exclude_work,
    load_selection,
    select_work,
)
from application.dto.command_execution_dto import ExecutionJob, ScheduledMessageBody

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence
    from domain.entities.work import Work


class DeliveryService:
    """作品の抽選から公開送信と配信履歴の確定までを調整する。
    設定の再確認・配信ロック・時間予算を管理する。
    抽選候補の管理・投稿内容の準備・状態遷移を各処理へ委ねる。"""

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
    ) -> None:
        """処理に必要な依存関係と設定を保持する。"""
        self.sources, self.works, self.timers = sources, works, timers
        self.history, self.locks = history, locks
        self.preparer, self.publisher = preparer, publisher
        self.guild_ids, self.clock = guild_ids, clock
        self.choose_work, self.budget_factory = choose_work, budget_factory

    def timer_matches(self, job: ScheduledMessageBody) -> bool:
        """定時投稿の条件が現在のタイマー設定と一致するかを確認する。"""
        timer = self.timers.find_by_guild(job["guild_id"])
        return (
            timer is not None
            and timer.active
            and timer.version == job["timer_version"]
            and timer.channel_id == job["channel_id"]
            and timer.source_guild_id == job["source_guild_id"]
        )

    def deliver(
        self, job: ExecutionJob | ScheduledMessageBody, execution: DeliveryExecution
    ) -> None:
        """抽選した作品を配信し、結果を実行履歴に記録する。"""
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
                selection = load_selection(
                    sources=self.sources,
                    works=self.works,
                    history=self.history,
                    guild_id=guild,
                    source_guild_id=source,
                    mode=mode,
                )
                while True:
                    budget.check()
                    work = select_work(selection, self.choose_work)
                    try:
                        prepared = self.preparer.prepare(work, source, budget)
                    except (WorkUnavailable, TooLarge) as error:
                        exclude_work(selection, work, store=self.works, error=error)
                        continue
                    if prepared is None:
                        exclude_work(selection, work, store=self.works)
                        continue

                    # 準備中の登録解除や自動投稿設定の変更を送信前に確認する。
                    channel = self.sources.find_by_id(source, work.channel_id)
                    current = self.works.find_by_id(
                        source, work.channel_id, work.message_id
                    )
                    if (
                        channel is None
                        or not channel.active
                        or current is None
                        or not current.active
                    ):
                        exclude_work(selection, work, store=self.works)
                        continue
                    if automatic and not self.timer_matches(job):
                        execution.skip("timer_changed")
                        return
                    if int(self.clock()) > job["deadline"]:
                        execution.expire()
                        return
                    budget.check()
                    execution.sending(
                        source_channel_id=prepared.source_channel_id,
                        message_id=prepared.message_id,
                        source_url=prepared.original_url,
                    )
                    try:
                        publish = (
                            self.publisher.post if automatic else self.publisher.reply
                        )
                        sent = publish(job, prepared.payload, prepared.files)
                    except (WorkUnavailable, TooLarge) as error:
                        # 送信開始後は実行状態を準備中へ戻してから引き直す。
                        execution.prepare_again()
                        exclude_work(selection, work, store=self.works, error=error)
                        continue
                    posted_at = self.clock()
                    execution.delivered(
                        posted_message_id=sent.id,
                        posted_timestamp_ms=int(posted_at * 1000),
                        posted_at=datetime.fromtimestamp(
                            posted_at, timezone.utc
                        ).isoformat(),
                    )
                    return
        finally:
            self.locks.release(guild, source, mode, job_id)
