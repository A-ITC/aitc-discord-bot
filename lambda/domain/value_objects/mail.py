"""問い合わせの入力値と送信先を定義する。"""

from dataclasses import dataclass, field
from enum import StrEnum

from domain.errors import InvalidCommand


class MailCategory(StrEnum):
    """問い合わせフォームの選択肢と送信履歴に使うカテゴリを表す。"""

    # 選択値にはメンバー名を使い、表示と履歴には日本語の値を使う。
    PRODUCT = "bot、AITC webページへの要望"
    MEMBER = "AITCメンバーへの要望、質問"
    OTHER = "その他"


@dataclass(frozen=True)
class MailDestination:
    """環境内で共通の問い合わせ送信先をギルドIDとチャンネルIDで表す。"""

    guild_id: str
    channel_id: str


@dataclass(frozen=True)
class Inquiry:
    """問い合わせフォームから受け付けた本文と送信者情報を保持する。

    履歴ではInteraction IDを使って重複送信を防ぎ、本文と表示名は送信先への投稿に使う。"""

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
        if (
            not isinstance(self.body, str)
            or not 1 <= len(self.body) <= 4000
            or not self.body.strip()
        ):
            raise InvalidCommand(
                "問い合わせ内容は空白以外の文字を含む1〜4,000文字で入力してください。"
            )
