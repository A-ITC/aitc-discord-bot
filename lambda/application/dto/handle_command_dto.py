"""受付ユースケースに渡す検証済みコマンドと、受付結果。"""
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, Required, TypedDict
from domain.value_objects.history_identity import HistoryIdentity

if TYPE_CHECKING:
    from .command_execution_dto import CommandExecutionInput


class CommandData(TypedDict, total=False):
    name: Required[str]
    type: Required[int]
    options: Required[dict[str, str | int | float | bool]]
    target_id: str


class CommandMessage(TypedDict):
    kind: Literal["command"]
    id: str
    timestamp: int
    guild_id: str
    channel_id: str
    application_id: str
    token: str
    roles: list[str]
    created_at: int
    deadline: int
    data: CommandData


class ReplyTarget(TypedDict):
    id: str
    application_id: str
    token: str


@dataclass(frozen=True, slots=True)
class HandleCommandInput:
    """署名・実行先・メッセージ形式の検証を終えた入力。"""

    message: CommandMessage = field(repr=False)
    identity: HistoryIdentity
    public_reply: bool
    command: "CommandExecutionInput" = field(repr=False)


@dataclass(frozen=True, slots=True)
class HandleCommandOutput:
    """処理終了・履歴保存失敗・手動復旧が必要な未完了を区別する。"""

    job_id: str
    status: Literal["completed", "receipt_failed", "incomplete"]
    newly_acknowledged: bool
