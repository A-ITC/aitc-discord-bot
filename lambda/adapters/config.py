"""Validate non-secret configuration at cold start."""

import os
import re
from dataclasses import dataclass
from collections.abc import Mapping
from domain.value_objects.discord_id import DiscordId


@dataclass(frozen=True)
class Config:
    """署名検証と実行先の制限に使う、秘密情報を含まない設定を保持する。
    環境変数から生成する際にApplication ID・公開鍵・許可ギルドを検証する。
    生成した設定は不変とし、HTTP受付処理へまとめて渡す。"""
    application_id: str
    public_key: bytes
    guild_ids: frozenset[str]

    @classmethod
    def from_environment(cls, env: Mapping[str, str] | None = None) -> "Config":
        """環境変数から設定を生成する。
        
        Args:
            env: 環境変数の辞書。Noneならos.environを使う。
        Returns:
            Config: 生成された設定。
        """
        env = os.environ if env is None else env
        application_id = env.get("DISCORD_APPLICATION_ID", "")
        public_key = env.get("DISCORD_PUBLIC_KEY", "")
        guild_ids = env.get("ALLOWED_GUILD_IDS", "").split(",")
        if not DiscordId.is_valid(application_id):
            raise ValueError("Invalid DISCORD_APPLICATION_ID")
        if not re.fullmatch(r"[0-9a-fA-F]{64}", public_key):
            raise ValueError("Invalid DISCORD_PUBLIC_KEY")
        guild_ids = [item.strip() for item in guild_ids]
        if not all(DiscordId.is_valid(item) for item in guild_ids):
            raise ValueError("Invalid ALLOWED_GUILD_IDS")
        return cls(
            application_id, 
            bytes.fromhex(public_key), 
            frozenset(guild_ids)
        )
