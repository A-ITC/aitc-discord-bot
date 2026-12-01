"""Repositories for each item type, composed lazily by the Lambda runtime."""
from .cooldown_repository import CooldownRepository
from .delivery_lock_repository import DeliveryLockRepository
from .management_history_repository import ManagementHistoryRepository
from .posting_history_repository import PostingHistoryRepository
from .source_channel_repository import SourceChannelRepository
from .timer_repository import TimerRepository
from .work_repository import WorkRepository


class GatchaRepositories:
    def __init__(self, *, table):
        self.sources = SourceChannelRepository(table=table)
        self.works = WorkRepository(table=table)
        self.timers = TimerRepository(table=table)
        self.posting_history = PostingHistoryRepository(table=table)
        self.management_history = ManagementHistoryRepository(table=table)
        self.delivery_locks = DeliveryLockRepository(table=table)
        self.cooldowns = CooldownRepository(table=table)

    def history_for(self, job):
        return self.posting_history if job["action"] in ("draw", "auto") else self.management_history
