"""作品の登録・配信で受け渡すDiscordの取得結果と投稿結果を定義する。"""

from dataclasses import dataclass

from .original_post import OriginalPost


@dataclass(frozen=True, slots=True)
class ChannelInfo:
    """対象ギルドのテキストチャンネルかを確認するための情報を保持する。"""

    id: str
    guild_id: str | None
    # 通常のテキストチャンネルとアナウンスチャンネルを対象にする。
    is_text: bool


@dataclass(frozen=True, slots=True)
class SourceMessage:
    """作品の登録・配信時に取得したメッセージの識別情報と元投稿を保持する。"""

    id: str
    channel_id: str
    # 本文も添付もないメッセージは識別情報だけを保持する。
    post: OriginalPost | None

    @property
    def has_content(self) -> bool:
        """元投稿に本文または添付ファイルがあるかを判定する。"""
        return self.post is not None and bool(
            self.post.content or self.post.attachments
        )


@dataclass(frozen=True, slots=True)
class MemberInfo:
    """ガチャ結果の投稿者名に使う登録元ギルドでのニックネームを保持する。"""

    nickname: str | None


@dataclass(frozen=True, slots=True)
class PublishedMessage:
    """配信履歴に記録する投稿または返信のメッセージIDを保持する。"""

    id: str
