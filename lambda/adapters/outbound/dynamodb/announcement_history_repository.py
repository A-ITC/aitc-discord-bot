"""既存のObjectTableにお知らせの配信履歴を保存する。"""

from collections.abc import Mapping

from adapters.outbound.dynamodb.item_converters import history_fields, string
from adapters.outbound.dynamodb.job_history_repository import JobHistoryRepository
from application.mappers.history_identity_mapper import history_identity
from application.dto.command_execution_dto import ExecutionJob, ScheduledMessageBody
from domain.entities.announcement_history import AnnouncementHistory
from domain.value_objects.history_identity import HistoryIdentity


class AnnouncementHistoryRepository(JobHistoryRepository[AnnouncementHistory]):
    """月替わりと周年の投稿履歴を保存する。"""

    _UPDATE_FIELDS = JobHistoryRepository._UPDATE_FIELDS | {"posted_message_id"}

    @staticmethod
    def _data(item: Mapping[str, object]) -> AnnouncementHistory:
        """履歴に保存された状態と投稿先メッセージIDを読み出す。"""
        return AnnouncementHistory(
            **history_fields(item),
            posted_message_id=string(item, "posted_message_id", optional=True),
        )

    def _partition(
        self, job: HistoryIdentity | ExecutionJob | ScheduledMessageBody
    ) -> str:
        """サーバーと投稿区分から履歴のパーティションキーを生成する。"""
        identity = history_identity(job)
        if identity.announcement_type is None:
            raise ValueError("Expected an announcement job")
        return f"ANNOUNCEMENT_HISTORY|{identity.guild_id}|{identity.announcement_type.category}"

    def _metadata(
        self, job: HistoryIdentity | ExecutionJob | ScheduledMessageBody
    ) -> dict[str, object]:
        """共通属性に投稿種別と手動・自動の区分を加える。"""
        identity = history_identity(job)
        return {
            **super()._metadata(identity),
            "type": identity.announcement_type.value,
            "mode": identity.mode,
        }
