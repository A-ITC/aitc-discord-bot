"""Validated Discord ID to Web member ID mappings owned by the bot."""
from dataclasses import dataclass
import re

from ...config import SNOWFLAKE


def validate_discord_id(value):
    if not isinstance(value, str) or not SNOWFLAKE.fullmatch(value):
        raise ValueError("discordId must be a Discord snowflake string")
    return value


@dataclass(frozen=True, slots=True)
class MemberMapping:
    discord_id: str
    member_id: str

    def __post_init__(self):
        validate_discord_id(self.discord_id)
        if (not isinstance(self.member_id, str) or not 1 <= len(self.member_id) <= 128
                or not self.member_id.strip() or re.search(r"[/\\?#\x00-\x1f]", self.member_id)):
            raise ValueError("memberId must be a nonempty, URL-safe Web member ID")
