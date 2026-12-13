"""Discord Snowflake validation and conversions at the protocol boundary."""
import re

from domain.errors import InvalidCommand

SNOWFLAKE_DIGITS = r"[0-9]{17,20}"
SNOWFLAKE = re.compile(SNOWFLAKE_DIGITS + r"\Z")
DISCORD_EPOCH_MS = 1420070400000
TIMESTAMP_SHIFT = 22


def is_snowflake(value: object) -> bool:
    """値が17〜20桁の数字からなるDiscord IDの文字列かを判定する。"""
    return isinstance(value, str) and SNOWFLAKE.fullmatch(value) is not None


def snowflake(value: object) -> str:
    """Discord IDの形式を検証し、不正ならInvalidCommandを送出する。"""
    if not is_snowflake(value):
        raise InvalidCommand("IDは文字列のDiscord IDを指定してください。")
    return value


def timestamp_ms(value: object) -> int:
    """Discord IDから生成時刻を復元し、epochミリ秒で返す。"""
    return (int(snowflake(value)) >> TIMESTAMP_SHIFT) + DISCORD_EPOCH_MS


def default_avatar_index(value: object) -> int:
    """Discord IDから既定アバターの番号を計算する。"""
    return (int(snowflake(value)) >> TIMESTAMP_SHIFT) % 6


def validate_discord_id(value: object) -> str:
    """Discord IDの形式を検証し、不正ならValueErrorを送出する。"""
    if not is_snowflake(value):
        raise ValueError("discordId must be a Discord snowflake string")
    return value


class SnowflakeValidator:
    """外部通信を行わず、識別子検証Portに従ってDiscord IDを検証する。"""

    def validate(self, value: object) -> str:
        """識別子検証Portの契約に従い、Discord IDの形式を検証する。"""
        return snowflake(value)
