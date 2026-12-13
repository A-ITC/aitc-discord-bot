"""Discord Snowflake validation and conversions at the protocol boundary."""
import re

from domain.errors import InvalidCommand

SNOWFLAKE_DIGITS = r"[0-9]{17,20}"
SNOWFLAKE = re.compile(SNOWFLAKE_DIGITS + r"\Z")
DISCORD_EPOCH_MS = 1420070400000
TIMESTAMP_SHIFT = 22


def is_snowflake(value: object) -> bool:
    return isinstance(value, str) and SNOWFLAKE.fullmatch(value) is not None


def snowflake(value: object) -> str:
    if not is_snowflake(value):
        raise InvalidCommand("IDは文字列のDiscord IDを指定してください。")
    return value


def timestamp_ms(value: object) -> int:
    return (int(snowflake(value)) >> TIMESTAMP_SHIFT) + DISCORD_EPOCH_MS


def default_avatar_index(value: object) -> int:
    return (int(snowflake(value)) >> TIMESTAMP_SHIFT) % 6


def validate_discord_id(value: object) -> str:
    if not is_snowflake(value):
        raise ValueError("discordId must be a Discord snowflake string")
    return value


class SnowflakeValidator:
    """Implement the domain's identifier contract without I/O."""

    def validate(self, value: object) -> str:
        return snowflake(value)
