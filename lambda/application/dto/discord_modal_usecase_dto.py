"""MODAL_SUBMITを扱うUsecaseの入出力を定義する。"""

from dataclasses import dataclass, field
from typing import Literal

from application.dto.command_request import ReplyTarget
from domain.value_objects.mail import Inquiry


@dataclass(frozen=True, slots=True)
class DiscordModalUseCaseInput:
    """モーダルの部品構造と実行者の検証を終えた問い合わせ。"""

    target: ReplyTarget = field(repr=False)
    inquiry: Inquiry = field(repr=False)


@dataclass(frozen=True, slots=True)
class DiscordModalUseCaseOutput:
    """モーダル送信の応答と通知の完了状態を返す。"""

    status: Literal["completed", "already_acknowledged", "notification_failed"]
