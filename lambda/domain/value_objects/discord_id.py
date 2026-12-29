"""Discord IDの形式と生成時刻を扱う。"""

import re
from dataclasses import dataclass

from domain.errors import InvalidCommand

SNOWFLAKE_DIGITS = r"[0-9]{17,20}"
SNOWFLAKE = re.compile(SNOWFLAKE_DIGITS + r"\Z")
DISCORD_EPOCH_MS = 1420070400000
TIMESTAMP_SHIFT = 22


@dataclass(frozen=True, slots=True)
class DiscordId:
    """17〜20桁の数字で表すDiscord IDの不変の値。

    受付時のID検証と、Interactionの生成時刻の取得に使う。"""

    value: str

    def __post_init__(self) -> None:
        """IDの文字列形式を検証する。"""
        if not self.is_valid(self.value):
            raise InvalidCommand("IDは文字列のDiscord IDを指定してください。")

    @staticmethod
    def is_valid(value: object) -> bool:
        """値がDiscord IDの文字列形式かを返す。"""
        return isinstance(value, str) and SNOWFLAKE.fullmatch(value) is not None

    @property
    def timestamp_ms(self) -> int:
        """IDから生成時刻をepochミリ秒で復元する。"""
        # 下位22ビットを除き、Discordの基準日時からの経過ミリ秒を取り出す。
        return (int(self.value) >> TIMESTAMP_SHIFT) + DISCORD_EPOCH_MS

    @property
    def default_avatar_index(self) -> int:
        """IDの時刻部分から既定アバターの番号を求める。"""
        return (int(self.value) >> TIMESTAMP_SHIFT) % 6
