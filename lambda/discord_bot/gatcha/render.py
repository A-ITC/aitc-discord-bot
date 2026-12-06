"""Components V2 with actual attachments, no automatic mentions."""
from datetime import datetime
import re
from urllib.parse import quote

from .errors import TooLarge
from ..valueobjects.component_type import ComponentType


def payload(message, files, profile_base, member_id):
    author = message["author"]
    user_id = author["id"]
    avatar = author.get("avatar")
    if isinstance(avatar, str) and re.fullmatch(r"(?:a_)?[0-9a-f]{32}", avatar):
        icon = f"https://cdn.discordapp.com/avatars/{user_id}/{avatar}.png"
    else:
        icon = f"https://cdn.discordapp.com/embed/avatars/{(int(user_id) >> 22) % 6}.png"
    title = f"# ✉️ AITC 作品ランダムガチャ 🎲\n<@{user_id}> の投稿"
    body = message.get("content", "")
    original_time = datetime.fromisoformat(message["timestamp"])
    if original_time.utcoffset() is None:
        raise ValueError("Original message timestamp must include a timezone")
    posted = f"元の投稿日時：<t:{int(original_time.timestamp())}:f>"
    if len(title) + len(body) + len(posted) + 30 > 4000:
        raise TooLarge("text_limit")
    components = [{"type": ComponentType.SECTION,
                   "components": [{"type": ComponentType.TEXT_DISPLAY, "content": title}],
                   "accessory": {"type": ComponentType.THUMBNAIL, "media": {"url": icon}}}]
    if body:
        components.append({"type": ComponentType.TEXT_DISPLAY, "content": body})
    components.append({"type": ComponentType.SEPARATOR, "divider": True})
    gallery_items = [{"media": {"url": f"attachment://{file['filename']}"}, "spoiler": file["spoiler"]}
                     for file in files if file["gallery"]]
    if gallery_items:
        components.append({"type": ComponentType.MEDIA_GALLERY, "items": gallery_items})
    components.extend({"type": ComponentType.FILE, "file": {"url": f"attachment://{file['filename']}"},
                       "spoiler": file["spoiler"]}
                      for file in files if not file["gallery"])
    components.append({"type": ComponentType.TEXT_DISPLAY, "content": posted})
    if member_id is not None:
        components.extend([
            {"type": ComponentType.SEPARATOR, "divider": True},
            {"type": ComponentType.SECTION,
             "components": [{"type": ComponentType.TEXT_DISPLAY, "content": "投稿者のプロフィール"}],
             "accessory": {"type": ComponentType.BUTTON, "style": 5, "label": "プロフィールWebページへ",
                           "url": profile_base.rstrip("/") + "/members-only/members/profile?id=" + quote(member_id, safe="")}},
        ])
    return {"flags": 32768, "allowed_mentions": {"parse": []},
            "components": [{"type": ComponentType.CONTAINER, "components": components}]}
