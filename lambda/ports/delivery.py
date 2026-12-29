"""配信で必要な履歴照会と、所有者付きロック。"""

from typing import Protocol

from domain.entities.gatcha_history import GatchaHistory


class DeliveryHistory(Protocol):
    """抽選候補の選定に使う直近の配信成功履歴を参照する。"""

    def list_recent_successes(
        self, guild_id: str, source_guild_id: str, mode: str, *, limit: int = 10
    ) -> list[GatchaHistory]:
        """投稿先・登録元・配信種別ごとに直近の成功履歴を指定件数まで取得する。"""
        ...


class DeliveryLocks(Protocol):
    """同じ投稿先・登録元・配信種別で抽選が重ならないようにロックを管理する。"""

    def acquire(
        self, guild_id: str, source_guild_id: str, mode: str, job_id: str, now: int
    ) -> None:
        """投稿先・登録元・配信種別の組み合わせに対する配信ロックを取得する。"""
        ...

    def release(
        self, guild_id: str, source_guild_id: str, mode: str, job_id: str
    ) -> None:
        """指定したジョブが所有する配信ロックを解放する。"""
        ...
