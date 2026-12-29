"""お知らせの投稿先確認と配信に必要な契約。"""

from typing import Protocol


class AnnouncementPublisher(Protocol):
    """お知らせの投稿先を確認し、本文を送信する。"""

    def channel_guild(self, channel_id: str) -> str | None:
        """チャンネルが所属するサーバーIDを返す。"""
        ...

    def publish(self, *, job_id: str, channel_id: str, content: str) -> str:
        """チャンネルに本文を投稿し、投稿したメッセージIDを返す。"""
        ...
