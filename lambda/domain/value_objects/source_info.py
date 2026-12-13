"""外部サービスのレスポンス形式に依存しない、取得情報。"""
from dataclasses import dataclass

from .original_post import OriginalPost


@dataclass(frozen=True, slots=True)
class ChannelInfo:
    id: str
    guild_id: str | None
    is_text: bool


@dataclass(frozen=True, slots=True)
class SourceMessage:
    id: str
    channel_id: str
    post: OriginalPost | None

    @property
    def has_content(self) -> bool:
        return self.post is not None and bool(self.post.content or self.post.attachments)


@dataclass(frozen=True, slots=True)
class MemberInfo:
    nickname: str | None


@dataclass(frozen=True, slots=True)
class PublishedMessage:
    id: str
