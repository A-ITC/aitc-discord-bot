"""Repositories for each item type, composed lazily by the Lambda runtime."""
from application.mappers.history_identity_mapper import history_identity
from adapters.outbound.dynamodb.delivery_lock_repository import DeliveryLockRepository
from adapters.outbound.dynamodb.slash_commands_history_repository import SlashCommandsHistoryRepository
from adapters.outbound.dynamodb.gatcha_history_repository import GatchaHistoryRepository
from adapters.outbound.dynamodb.source_channel_repository import SourceChannelRepository
from adapters.outbound.dynamodb.timer_repository import TimerRepository
from adapters.outbound.dynamodb.work_repository import WorkRepository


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
        from adapters.outbound.dynamodb.mail_repository import MailRepository
        self.mail = MailRepository(table=table)

    def history_for(self, job) -> GatchaHistoryRepository | SlashCommandsHistoryRepository:
        return self.gatcha_history if history_identity(job).is_posting else self.slash_commands_history
