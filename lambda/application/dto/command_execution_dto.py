"""HTTP・SQS共通の検証済み入力、Strategyコンテキスト、実行計画と結果。"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Required, TypedDict

from .command_request import CommandMessageBody
from domain.errors import InvalidCommand
from domain.value_objects.command import Command, CommandActor
from domain.value_objects.command_action import CommandAction
from ports.execution import CommandExecution


class JobAction(TypedDict):
    command: str
    sub_command: str


class ManagementArgs(TypedDict, total=False):
    guild: str
    channel: str
    message_id: str
    slots: list[dict[str, int]]


class ExecutionJob(TypedDict, total=False):
    """Strategyの検証後に作る内部実行データ。SQSの入力形式ではない。"""

    id: Required[str]
    timestamp: Required[int]
    guild_id: Required[str]
    channel_id: Required[str]
    source_guild_id: Required[str]
    created_at: Required[int]
    deadline: Required[int]
    action: Required[JobAction]
    application_id: str
    token: str
    timer_version: str
    args: ManagementArgs


# 実行処理は境界で検証済みの辞書を受け取る。
type ScheduledMessageBody = dict[str, object]


type ExecutionInputJob = CommandMessageBody | ScheduledMessageBody


@dataclass(frozen=True, slots=True)
class CommandExecutionInput:
    """受信境界で形式検証済みの1件。SQSのRecordsやJSON文字列は渡さない。"""

    job: ExecutionInputJob = field(repr=False)
    command: Command | None = None
    failure: InvalidCommand | None = field(default=None, repr=False)
    message_menu: bool = False
    action: CommandAction | None = None
    actor: CommandActor | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class CommandExecutionOutput:
    """1件の処理完了。業務上の成功・失敗は履歴に記録する。

    再試行が必要な場合はこの結果を返さず、例外を呼び出し元へ伝える。
    """

    job_id: str


@dataclass(frozen=True, slots=True)
class CommandContext:
    message: CommandMessageBody = field(repr=False)
    command: Command
    action: CommandAction
    message_menu: bool = False
    actor: CommandActor | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class ExecutionPlan:
    """Strategyが内部で決めた操作。runはリース取得後にだけ呼ぶ。"""

    job: ExecutionJob | ScheduledMessageBody = field(repr=False)
    run: Callable[[CommandExecution], str | None] = field(repr=False)
    posting: bool = False
    automatic: bool = False
