"""通常コマンドの検証済み入力と返信先の共通契約を定義する。"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Required, TypedDict
from domain.value_objects.history_identity import HistoryIdentity

if TYPE_CHECKING:
    from .command_execution_dto import CommandExecutionInput


class CommandData(TypedDict, total=False):
    name: Required[str]
    type: Required[int]
    options: Required[dict[str, str | int | float | bool]]
    target_id: str


# メッセージの属性・制約は境界のCommandMessageへ集約する。
type CommandMessageBody = dict[str, object]


class ReplyTarget(TypedDict):
    id: str
    application_id: str
    token: str


@dataclass(frozen=True, slots=True)
class CommandRequest:
    """署名・実行先・メッセージ形式の検証を終えた入力。"""

    message: CommandMessageBody = field(repr=False)
    identity: HistoryIdentity
    public_reply: bool
    command: "CommandExecutionInput" = field(repr=False)
