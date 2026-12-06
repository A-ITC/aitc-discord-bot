"""Immutable content passed between source adapters, preparation and rendering."""
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class OriginalPost:
    """Discordから取得した元投稿を描画用に正規化した不変の値。
    投稿者の情報・本文・元の投稿日時を保持する。
    投稿日時にはタイムゾーンを必須とし、通信形式から描画を切り離す。"""
    author_id: str
    username: str
    global_name: str | None
    avatar: str | None
    content: str
    posted_at: datetime

    @classmethod
    def from_discord(cls, message):
        author = message["author"]
        posted_at = datetime.fromisoformat(message["timestamp"])
        if posted_at.utcoffset() is None:
            raise ValueError("Original message timestamp must include a timezone")
        return cls(author["id"], author.get("username") or "不明な投稿者", author.get("global_name"),
                   author.get("avatar"), message.get("content", ""), posted_at)


@dataclass(frozen=True)
class PreparedWork:
    """公開送信の準備を終えた作品の情報をまとめる。
    元投稿の識別情報・URL・描画済みペイロード・再添付データを保持する。
    準備処理の結果として配信処理へ渡し、ジョブ状態は管理しない。"""
    source_channel_id: str
    message_id: str
    original_url: str
    payload: dict
    files: list
