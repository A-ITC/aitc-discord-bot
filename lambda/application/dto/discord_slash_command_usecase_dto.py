"""APPLICATION_COMMANDを扱うUsecaseの入出力を定義する。"""

from dataclasses import dataclass, field
from typing import Literal

from application.dto.command_request import CommandRequest, ReplyTarget
from domain.value_objects.mail import MailDestination


@dataclass(frozen=True, slots=True)
class MailCommandRequest:
    """入力変換済みのモーダル表示または問い合わせ先の設定要求。"""

    target: ReplyTarget = field(repr=False)
    user_id: str
    guild_id: str
    channel_id: str
    open_modal: bool
    destination: MailDestination | None = None
    roles: list[str] = field(default_factory=list)
    failure: str | None = None


@dataclass(frozen=True, slots=True)
class DiscordSlashCommandUseCaseInput:
    """通常コマンドまたはmailコマンドの検証済み入力。"""

    command: CommandRequest | MailCommandRequest = field(repr=False)


@dataclass(frozen=True, slots=True)
class DiscordSlashCommandUseCaseOutput:
    """コマンドの処理結果と必要な同期応答を返す。"""

    job_id: str
    status: Literal[
        "completed",
        "receipt_failed",
        "incomplete",
        "modal_opened",
        "rejected",
        "already_acknowledged",
    ]
    newly_acknowledged: bool = False
    response: dict[str, object] | None = field(default=None, repr=False)
    message: str | None = None
