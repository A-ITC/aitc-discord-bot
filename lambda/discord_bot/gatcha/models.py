"""Immutable content passed between source adapters, preparation and rendering."""
from dataclasses import dataclass
from datetime import datetime
import mimetypes

from .errors import TooLarge


@dataclass(frozen=True, slots=True)
class OriginalAttachment:
    """元投稿の添付情報。画像・動画のCDN参照とファイルの再添付を分ける。"""
    filename: str
    url: str
    content_type: str | None
    size: int | None

    @property
    def is_gallery(self):
        media_type = self.content_type or mimetypes.guess_type(self.filename)[0] or ""
        return media_type.lower().startswith(("image/", "video/"))

    @property
    def spoiler(self):
        return self.filename.startswith("SPOILER_")


@dataclass(frozen=True, slots=True)
class OriginalPost:
    """Discordから取得した元投稿を描画用に正規化した不変の値。
    投稿者・本文・添付情報・タイムゾーン付き日時を保持する。
    画像・動画は元のCDN URLで表示し、その他の添付は再アップロードする。"""
    author_id: str
    username: str
    global_name: str | None
    avatar: str | None
    content: str
    posted_at: datetime
    attachments: tuple[OriginalAttachment, ...]

    @classmethod
    def from_discord(cls, message):
        author = message["author"]
        posted_at = datetime.fromisoformat(message["timestamp"])
        if posted_at.utcoffset() is None:
            raise ValueError("Original message timestamp must include a timezone")
        attachments = message.get("attachments", [])
        if not isinstance(attachments, list) or len(attachments) > 10:
            raise TooLarge("attachment_count")
        return cls(author["id"], author.get("username") or "不明な投稿者", author.get("global_name"),
                   author.get("avatar"), message.get("content") or "", posted_at,
                   tuple(OriginalAttachment(item.get("filename") or "file", item["url"],
                                            item.get("content_type"), item.get("size")) for item in attachments))


@dataclass(frozen=True)
class PreparedWork:
    """公開送信の準備を終えた作品の情報をまとめる。
    元投稿の識別情報・URL・Components V2のペイロードと再添付データを保持する。
    準備処理の結果として配信処理へ渡し、ジョブ状態は管理しない。"""
    source_channel_id: str
    message_id: str
    original_url: str
    payload: dict
    files: list
