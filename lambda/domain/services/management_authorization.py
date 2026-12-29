"""AITCの管理操作に必要な権限を検証する。"""

from collections.abc import Collection

from domain.errors import InvalidCommand

ADMIN_ROLE_ID = "840827308251283456"


def require_management(
    *,
    guild_id: str,
    roles: Collection[str],
    management_guild_id: str,
) -> None:
    """実行元がAITCサーバーで、実行者が指定管理者かを確認する。"""
    if guild_id != management_guild_id or ADMIN_ROLE_ID not in roles:
        raise InvalidCommand("AITCサーバーの指定管理者ロールが必要です。")
