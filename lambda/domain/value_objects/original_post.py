"""ガチャ結果の表示に使う元投稿と添付ファイルの情報を定義する。"""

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
        """ギャラリーに表示する画像または動画かを判定する。"""
        # Discordからメディアタイプを取得できなかった場合は、拡張子から推定する。
        media_type = self.content_type or mimetypes.guess_type(self.filename)[0] or ""
        return media_type.lower().startswith(("image/", "video/"))

    @property
    def spoiler(self):
        """元のファイル名からネタバレ防止の非表示設定を判定する。"""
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
