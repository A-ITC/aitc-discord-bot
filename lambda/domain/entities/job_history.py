from dataclasses import dataclass

from domain.value_objects.history_status import HistoryStatus


@dataclass(frozen=True, slots=True, kw_only=True)
class JobHistory:
    """各種履歴で共通する識別情報と実行状態の不変の値。
    実行先・登録元・リース・処理結果・通知の確定先を保持する。
    Repositoryからの取得結果として返し、保存中の状態を読み取り側へ伝える。"""

    job_id: str
    timestamp: int
    guild_id: str
    channel_id: str
    status: HistoryStatus
    source_guild_id: str | None = None
    lease_until: int | None = None
    result: str | None = None
    notification_text: str | None = None
    completion_status: HistoryStatus | None = None
