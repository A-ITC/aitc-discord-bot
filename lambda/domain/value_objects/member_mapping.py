"""Botが管理するDiscordユーザーIDとWebメンバーIDの対応を定義する。"""

from dataclasses import dataclass
import re

from domain.value_objects.discord_id import DiscordId


@dataclass(frozen=True, slots=True)
class MemberMapping:
    """DiscordユーザーIDとWebメンバーIDの対応を表す不変の値。
    生成時にDiscord IDの形式と、メンバーIDの長さ・使用文字を検証する。
    プロフィールへのリンク作成に使い、Web側のメンバー存在確認は行わない。"""

    discord_id: str
    member_id: str

    def __post_init__(self) -> None:
        """対応表の保存・読み取り時に両方のIDの形式を検証する。"""
        self.validate_discord_id(self.discord_id)

        # プロフィールURLに使うため、区切り文字や制御文字を含むIDを拒否する。
        if (
            not isinstance(self.member_id, str)
            or not 1 <= len(self.member_id) <= 128
            or not self.member_id.strip()
            or re.search(r"[/\\?#\x00-\x1f]", self.member_id)
        ):
            raise ValueError("memberId must be a nonempty, URL-safe Web member ID")

    @staticmethod
    def validate_discord_id(value: str) -> str:
        """対応表で使うDiscord IDを検証し、文字列を返す。"""
        if not DiscordId.is_valid(value):
            raise ValueError("discordId must be a Discord snowflake string")
        return value
