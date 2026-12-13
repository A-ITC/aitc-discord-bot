"""取得済みのユーザー情報からDiscord表示用の名前とアイコンURLを構築する。"""
import re

from adapters.inbound.discord.snowflake import default_avatar_index


def format_display_name(
    username: str,
    *,
    global_name: str | None = None,
    nickname: str | None = None,
) -> str:
    """ニックネーム・全体表示名・ユーザー名の順に選び、Markdown用に整形する。"""
    name = nickname or global_name or username
    name = re.sub(r"[\x00-\x1f]", " ", name)
    return re.sub(r"([\\`*_{}\[\]()#+.!|>~])", r"\\\1", name)


def build_avatar_url(user_id: str, avatar: str | None) -> str:
    """アバターのハッシュからURLを構築し、未設定・不正な場合は既定画像を返す。"""
    if isinstance(avatar, str) and re.fullmatch(r"(?:a_)?[0-9a-f]{32}", avatar):
        return f"https://cdn.discordapp.com/avatars/{user_id}/{avatar}.png"
    return f"https://cdn.discordapp.com/embed/avatars/{default_avatar_index(user_id)}.png"
