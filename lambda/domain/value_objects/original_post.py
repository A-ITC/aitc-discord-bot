"""Immutable content passed between source adapters, preparation and rendering."""
from dataclasses import dataclass
from datetime import datetime
import mimetypes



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
