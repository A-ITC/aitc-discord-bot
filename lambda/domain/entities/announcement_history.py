"""お知らせの実行・投稿結果を表す履歴。"""

from dataclasses import dataclass

from domain.entities.job_history import JobHistory


@dataclass(frozen=True, slots=True, kw_only=True)
class AnnouncementHistory(JobHistory):
    """共通の実行状態と投稿したDiscordメッセージIDを保持する。"""

    posted_message_id: str | None = None
