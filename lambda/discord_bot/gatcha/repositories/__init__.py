"""Repositories for each item type, composed lazily by the Lambda runtime."""
from .delivery_lock_repository import DeliveryLockRepository
from .slash_commands_history_repository import SlashCommandsHistoryRepository
from .gatcha_history_repository import GatchaHistoryRepository
from .source_channel_repository import SourceChannelRepository
from .timer_repository import TimerRepository
from .work_repository import WorkRepository


class GatchaRepositories:
    """gatchaで使用する種別ごとのRepositoryを組み立てる。
    一つのDynamoDBテーブルを各Repositoryへ共有する。
    ジョブの履歴識別情報から、投稿履歴とコマンド履歴を選択する。"""
    def __init__(self, *, table):
        self.sources = SourceChannelRepository(table=table)
        self.works = WorkRepository(table=table)
        self.timers = TimerRepository(table=table)
        self.gatcha_history = GatchaHistoryRepository(table=table)
        self.slash_commands_history = SlashCommandsHistoryRepository(table=table)
        self.delivery_locks = DeliveryLockRepository(table=table)

    def history_for(self, job) -> GatchaHistoryRepository | SlashCommandsHistoryRepository:
        from ..jobs import HistoryIdentity
        return self.gatcha_history if HistoryIdentity.from_job(job).is_posting else self.slash_commands_history
