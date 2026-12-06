"""Repositories for each item type, composed lazily by the Lambda runtime."""
from .cooldown_repository import CooldownRepository
from .delivery_lock_repository import DeliveryLockRepository
from .slash_commands_history_repository import SlashCommandsHistoryRepository
from .gatcha_history_repository import GatchaHistoryRepository
from .source_channel_repository import SourceChannelRepository
from .timer_repository import TimerRepository
from .work_repository import WorkRepository


class GatchaRepositories:
    def __init__(self, *, table):
        self.sources = SourceChannelRepository(table=table)
        self.works = WorkRepository(table=table)
        self.timers = TimerRepository(table=table)
        self.gatcha_history = GatchaHistoryRepository(table=table)
        self.slash_commands_history = SlashCommandsHistoryRepository(table=table)
        self.delivery_locks = DeliveryLockRepository(table=table)
        self.cooldowns = CooldownRepository(table=table)

    def history_for(self, job) -> GatchaHistoryRepository | SlashCommandsHistoryRepository:
        from ...commands.history import is_gatcha_post
        return self.gatcha_history if is_gatcha_post(job) else self.slash_commands_history
