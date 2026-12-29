from dataclasses import dataclass
from typing import Literal

from domain.entities.job_history import JobHistory


@dataclass(frozen=True, slots=True, kw_only=True)
class GatchaHistory(JobHistory):
    """作品の配信結果を表す不変の履歴。
    共通の実行状態に加え、手動・自動の区分と元投稿・配信先の情報を保持する。
    成功時には配信メッセージIDと実際の投稿日時を記録する。"""

    mode: Literal["MANUAL", "AUTO"]
    source_channel_id: str | None = None
    message_id: str | None = None
    source_url: str | None = None
    posted_message_id: str | None = None
    posted_timestamp_ms: int | None = None
    posted_at: str | None = None
    # Legacy two-message history remains readable; new sends do not populate these.
    details_payload_json: str | None = None
    details_message_id: str | None = None
