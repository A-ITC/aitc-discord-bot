"""One Components V2 post with attribution, source text, CDN media and uploaded files."""
import re
from urllib.parse import quote

from domain.errors import TooLarge
from domain.value_objects.original_post import OriginalPost
from adapters.outbound.discord.models import original_post
from adapters.shared.discord.component_type import ComponentType
from adapters.inbound.discord.snowflake import default_avatar_index


def payload(message, profile_base, member_id, *, source_url, nickname=None, files=()):
    # Normalize only at the compatibility boundary; application code supplies OriginalPost.
    if isinstance(message, dict):
        message = original_post(message)
    name = nickname or message.global_name or message.username
    name = re.sub(r"[\x00-\x1f]", " ", name)
    name = re.sub(r"([\\`*_{}\[\]()#+.!|>~])", r"\\\1", name)
    user_id, avatar = message.author_id, message.avatar
    if isinstance(avatar, str) and re.fullmatch(r"(?:a_)?[0-9a-f]{32}", avatar):
        icon = f"https://cdn.discordapp.com/avatars/{user_id}/{avatar}.png"
    else:
        icon = f"https://cdn.discordapp.com/embed/avatars/{default_avatar_index(user_id)}.png"
    title = f"# ✉️ AITC 作品ランダムガチャ 🎲\n🎲ガチャ結果\n{name}さん (<@{user_id}>) からの投稿\n{source_url}"
    body = message.content
    posted = f"-# 元の投稿日時：<t:{int(message.posted_at.timestamp())}:f>"
    profile_label = "投稿者のプロフィール"
    if len(title) + len(body) + len(posted) + (len(profile_label) if member_id is not None else 0) > 4000:
        raise TooLarge("text_limit")
    components = [{"type": ComponentType.SECTION,
                   "components": [{"type": ComponentType.TEXT_DISPLAY, "content": title}],
                   "accessory": {"type": ComponentType.THUMBNAIL, "media": {"url": icon}}}]
    components.append({"type": ComponentType.SEPARATOR, "divider": True})
    if body:
        components.append({"type": ComponentType.TEXT_DISPLAY, "content": body})
    gallery = [{"media": {"url": attachment.url}, "spoiler": attachment.spoiler}
               for attachment in message.attachments if attachment.is_gallery]
    if gallery:
        components.append({"type": ComponentType.MEDIA_GALLERY, "items": gallery})
    components.extend({"type": ComponentType.FILE, "file": {"url": "attachment://" + file["filename"]},
                       "spoiler": file["spoiler"]} for file in files)
    components.append({"type": ComponentType.TEXT_DISPLAY, "content": posted})
    if member_id is not None:
        components.extend([
            {"type": ComponentType.SEPARATOR, "divider": True},
            {"type": ComponentType.SECTION,
             "components": [{"type": ComponentType.TEXT_DISPLAY, "content": profile_label}],
             "accessory": {"type": ComponentType.BUTTON, "style": 5, "label": "プロフィールWebページへ",
                           "url": profile_base.rstrip("/") + "/members-only/members/profile?id=" + quote(member_id, safe="")}},
        ])
    return {"flags": 32768, "allowed_mentions": {"parse": []},
            "components": [{"type": ComponentType.CONTAINER, "components": components}]}
