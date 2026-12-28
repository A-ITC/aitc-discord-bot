"""Botが管理するDiscordユーザーIDとWebメンバーIDの対応を定義する。"""
from dataclasses import InitVar, dataclass
import re
from ports.identifier_validator import IdentifierValidator


@dataclass(frozen=True, slots=True)
class MemberMapping:
    """DiscordユーザーIDとWebメンバーIDの対応を表す不変の値。
    生成時にDiscord IDの形式と、メンバーIDの長さ・使用文字を検証する。
    プロフィールへのリンク作成に使い、Web側のメンバー存在確認は行わない。"""
    discord_id: str
    member_id: str
    identifiers: InitVar[IdentifierValidator]

    def __post_init__(self, identifiers: IdentifierValidator):
        """対応表の保存・読み取り時に両方のIDの形式を検証する。"""
        try:
            identifiers.validate(self.discord_id)
        except ValueError:
            raise ValueError("discordId must be a Discord snowflake string") from None

        # プロフィールURLに使うため、区切り文字や制御文字を含むIDを拒否する。
        if (not isinstance(self.member_id, str) or not 1 <= len(self.member_id) <= 128
                or not self.member_id.strip() or re.search(r"[/\\?#\x00-\x1f]", self.member_id)):
            raise ValueError("memberId must be a nonempty, URL-safe Web member ID")
