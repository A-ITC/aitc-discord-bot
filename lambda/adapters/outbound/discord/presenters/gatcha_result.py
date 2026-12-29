"""取得済みのガチャ結果をDiscordのComponents V2投稿データへ変換する。"""

from __future__ import annotations
from typing import TYPE_CHECKING

from urllib.parse import quote

from domain.errors import TooLarge
from domain.value_objects.original_post import OriginalPost
from adapters.outbound.discord.presenters.user_display import (
    build_avatar_url,
    format_display_name,
)
from adapters.shared.discord.component_type import ComponentType

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any


def build_gatcha_result_payload(
    post: OriginalPost,
    profile_base: str,
    member_id: str | None,
    *,
    source_url: str,
    nickname: str | None = None,
    files: Sequence[dict[str, Any]] = (),
) -> dict:
    """元投稿と表示用の補助情報から、送信用ペイロードを構築する。"""
    name = format_display_name(
        post.username, global_name=post.global_name, nickname=nickname
    )
    user_id = post.author_id
    icon = build_avatar_url(user_id, post.avatar)
    title = f"# ✉️ AITC 作品ランダムガチャ 🎲\n🎲ガチャ結果\n{name}さん (<@{user_id}>) からの投稿\n{source_url}"
    body = post.content
    posted = f"-# 元の投稿日時：<t:{int(post.posted_at.timestamp())}:f>"
    profile_label = "投稿者のプロフィール"
    if (
        len(title)
        + len(body)
        + len(posted)
        + (len(profile_label) if member_id is not None else 0)
        > 4000
    ):
        raise TooLarge("text_limit")
    components = [
        {
            "type": ComponentType.SECTION,
            "components": [
                {
                    "type": ComponentType.TEXT_DISPLAY,
                    "content": title,
                }
            ],
            "accessory": {
                "type": ComponentType.THUMBNAIL,
                "media": {"url": icon},
            },
        }
    ]
    components.append(
        {
            "type": ComponentType.SEPARATOR,
            "divider": True,
        }
    )
    if body:
        components.append(
            {
                "type": ComponentType.TEXT_DISPLAY,
                "content": body,
            }
        )
    gallery = [
        {
            "media": {"url": attachment.url},
            "spoiler": attachment.spoiler,
        }
        for attachment in post.attachments
        if attachment.is_gallery
    ]
    if gallery:
        components.append(
            {
                "type": ComponentType.MEDIA_GALLERY,
                "items": gallery,
            }
        )
    components.extend(
        {
            "type": ComponentType.FILE,
            "file": {"url": "attachment://" + file["filename"]},
            "spoiler": file["spoiler"],
        }
        for file in files
    )
    components.append(
        {
            "type": ComponentType.TEXT_DISPLAY,
            "content": posted,
        }
    )
    if member_id is not None:
        components.extend(
            [
                {
                    "type": ComponentType.SEPARATOR,
                    "divider": True,
                },
                {
                    "type": ComponentType.SECTION,
                    "components": [
                        {
                            "type": ComponentType.TEXT_DISPLAY,
                            "content": profile_label,
                        }
                    ],
                    "accessory": {
                        "type": ComponentType.BUTTON,
                        "style": 5,
                        "label": "プロフィールWebページへ",
                        "url": profile_base.rstrip("/")
                        + "/members-only/members/profile?id="
                        + quote(member_id, safe=""),
                    },
                },
            ]
        )
    return {
        "flags": 32768,
        "allowed_mentions": {"parse": []},
        "components": [
            {
                "type": ComponentType.CONTAINER,
                "components": components,
            }
        ],
    }
