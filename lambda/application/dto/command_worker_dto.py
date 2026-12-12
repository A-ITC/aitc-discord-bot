"""ワーカーの検証済み入力、Strategyコンテキスト、実行計画と処理結果。"""
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, Required, TypedDict

from .command_intake_dto import CommandData, CommandMessage
from domain.errors import InvalidCommand
from domain.value_objects.command import Command


class JobAction(TypedDict):
    command: str
    sub_command: str


class ManagementArgs(TypedDict, total=False):
    guild: str
    channel: str
    message_id: str
    slots: list[dict[str, int]]


class GatchaJob(TypedDict, total=False):
    """既存の管理・抽選ジョブとscheduledジョブの共通契約。"""

    id: Required[str]
    timestamp: Required[int]
    guild_id: Required[str]
    channel_id: Required[str]
    source_guild_id: Required[str]
    created_at: Required[int]
    deadline: Required[int]
    action: Required[JobAction]
    version: Literal[1]
    kind: Literal["scheduled"]
    application_id: str
    token: str
    timer_version: str
    args: ManagementArgs


type WorkerJob = CommandMessage | GatchaJob


@dataclass(frozen=True, slots=True)
class CommandWorkerInput:
    """受信境界で形式検証済みの1件。SQSのRecordsやJSON文字列は渡さない。"""

    job: WorkerJob = field(repr=False)
    command: Command | None = None
    failure: InvalidCommand | None = field(default=None, repr=False)
    message_menu: bool = False
    trusted_legacy: bool = False


@dataclass(frozen=True, slots=True)
class CommandWorkerOutput:
    """1件の処理完了。業務上の成功・失敗は履歴に記録する。

    再試行が必要な場合はこの結果を返さず、例外を呼び出し元へ伝える。
    """

    job_id: str


@dataclass(frozen=True, slots=True)
class CommandContext:
    message: CommandMessage | dict = field(repr=False)
    command: Command
    legacy_job: GatchaJob | None = field(default=None, repr=False)
    message_menu: bool = False


@dataclass(frozen=True, slots=True)
class ExecutionPlan:
    """Strategyが内部で決めた操作。runはリース取得後にだけ呼ぶ。"""

    job: WorkerJob = field(repr=False)
    run: Callable[[object], str | None] = field(repr=False)
    posting: bool = False
