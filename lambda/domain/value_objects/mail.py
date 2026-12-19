"""問い合わせの入力値と送信先を定義する。"""
from dataclasses import dataclass, field
from enum import StrEnum

from domain.errors import InvalidCommand


class MailCategory(StrEnum):
    """問い合わせのカテゴリを表す。"""
    PRODUCT = "bot、AITC webページへの要望"
    MEMBER = "AITCメンバーへの要望、質問"
    OTHER = "その他"


@dataclass(frozen=True)
class MailDestination:
    """問い合わせの共通送信先を表す。"""
    guild_id: str
    channel_id: str


@dataclass(frozen=True)
class Inquiry:
    """問い合わせ本文と履歴へ記録できる識別情報を保持する。"""
    interaction_id: str
    user_id: str
    user_name: str
    guild_id: str
    channel_id: str
    timestamp_ms: int
    category: MailCategory
    body: str = field(repr=False)

    def __post_init__(self):
        """本文の長さと空白だけの入力を検証する。"""
        if not isinstance(self.body, str) or not 1 <= len(self.body) <= 4000 or not self.body.strip():
            raise InvalidCommand("問い合わせ内容は空白以外の文字を含む1〜4,000文字で入力してください。")
