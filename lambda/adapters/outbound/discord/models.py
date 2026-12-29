"""Map Discord messages at the external data boundary."""

from __future__ import annotations
from typing import TYPE_CHECKING

from datetime import datetime
from domain.errors import TooLarge
from domain.value_objects.original_post import OriginalPost, OriginalAttachment

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any


def original_post(message: Mapping[str, Any]) -> OriginalPost:
    """Discordの応答を元投稿の値へ変換する。"""
    author = message["author"]
    posted_at = datetime.fromisoformat(message["timestamp"])
    if posted_at.utcoffset() is None:
        raise ValueError("Original message timestamp must include a timezone")
    attachments = message.get("attachments", [])
    if not isinstance(attachments, list) or len(attachments) > 10:
        raise TooLarge("attachment_count")
    return OriginalPost(
        author["id"],
        author.get("username") or "不明な投稿者",
        author.get("global_name"),
        author.get("avatar"),
        message.get("content") or "",
        posted_at,
        tuple(
            OriginalAttachment(
                item.get("filename") or "file",
                item["url"],
                item.get("content_type"),
                item.get("size"),
            )
            for item in attachments
        ),
    )
