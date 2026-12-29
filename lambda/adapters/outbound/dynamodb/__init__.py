"""Repositories for each item type, composed lazily by the Lambda runtime."""

from __future__ import annotations
from typing import TYPE_CHECKING

from application.mappers.history_identity_mapper import history_identity
from adapters.outbound.dynamodb.announcement_history_repository import (
    AnnouncementHistoryRepository,
)
from adapters.outbound.dynamodb.delivery_lock_repository import DeliveryLockRepository
from adapters.outbound.dynamodb.slash_commands_history_repository import (
    SlashCommandsHistoryRepository,
)
from adapters.outbound.dynamodb.gatcha_history_repository import GatchaHistoryRepository
from adapters.outbound.dynamodb.source_channel_repository import SourceChannelRepository
from adapters.outbound.dynamodb.timer_repository import TimerRepository
from adapters.outbound.dynamodb.work_repository import WorkRepository

if TYPE_CHECKING:
    from typing import Any
    from application.dto.command_execution_dto import ExecutionJob, ScheduledMessageBody
    from domain.value_objects.history_identity import HistoryIdentity


class GatchaRepositories:
    """gatchaで使用する種別ごとのRepositoryを組み立てる。
    一つのDynamoDBテーブルを各Repositoryへ共有する。
    ジョブの履歴識別情報から、投稿履歴とコマンド履歴を選択する。"""

    def __init__(self, *, table: Any) -> None:
        """処理に必要な依存関係と設定を保持する。"""
        self.sources = SourceChannelRepository(table=table)
        self.works = WorkRepository(table=table)
        self.timers = TimerRepository(table=table)
        self.gatcha_history = GatchaHistoryRepository(table=table)
        self.announcement_history = AnnouncementHistoryRepository(table=table)
        self.slash_commands_history = SlashCommandsHistoryRepository(table=table)
        self.delivery_locks = DeliveryLockRepository(table=table)
        from adapters.outbound.dynamodb.mail_repository import MailRepository

        self.mail = MailRepository(table=table)

    def history_for(
        self, job: HistoryIdentity | ExecutionJob | ScheduledMessageBody
    ) -> (
        GatchaHistoryRepository
        | AnnouncementHistoryRepository
        | SlashCommandsHistoryRepository
    ):
        """ジョブに対応する履歴リポジトリを選択する。"""
        identity = history_identity(job)
        if identity.announcement_type is not None:
            return self.announcement_history
        return (
            self.gatcha_history if identity.is_posting else self.slash_commands_history
        )
