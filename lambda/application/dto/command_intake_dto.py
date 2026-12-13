"""受付ユースケースに渡す検証済みコマンドと、受付結果。"""
from dataclasses import dataclass, field
from typing import Literal, Required, TypedDict
from domain.value_objects.history_identity import HistoryIdentity


class CommandOption(TypedDict, total=False):
    name: Required[str]
    type: Required[int]
    options: list["CommandOption"]
    value: str | int | float | bool


class CommandData(TypedDict, total=False):
    name: Required[str]
    type: Required[int]
    options: list[CommandOption]
    target_id: str


class CommandMessage(TypedDict):
    version: Literal[1]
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
class CommandIntakeInput:
    """署名・実行先・メッセージ形式の検証を終えた入力。"""

    message: CommandMessage = field(repr=False)
    identity: HistoryIdentity


@dataclass(frozen=True, slots=True)
class CommandIntakeOutput:
    """送信結果不明を、確実な受付成功や履歴保存失敗と区別する。"""

    job_id: str
    status: Literal["queued", "receipt_failed", "enqueue_unknown"]
    newly_acknowledged: bool
