"""Pure hierarchical selection produces one plan for the common execution runner."""
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Protocol

from ..gatcha.errors import InvalidCommand
from .messages import execution_job, normalize_context_menu


class UnsupportedCommand(InvalidCommand):
    pass


@dataclass(frozen=True)
class CommandContext:
    message: dict
    node: dict
    legacy_job: dict | None = None

    def child(self, node):
        return replace(self, node=node)


@dataclass(frozen=True)
class ExecutionPlan:
    job: dict
    run: Callable[[object], str | None]
    posting: bool = False


class Strategy(Protocol):
    def execute(self, context: CommandContext) -> ExecutionPlan: ...


class BranchStrategy:
    """Validate one selection, then delegate without acquiring leases or doing I/O."""
    def __init__(self, children: Mapping[str, Strategy], child_type: int):
        self.children, self.child_type = children, child_type

    def execute(self, context):
        node = context.node
        options = node.get("options", [])
        if "value" in node or len(options) != 1:
            raise InvalidCommand("サブコマンドを指定してください。")
        selected = options[0]
        strategy = self.children.get(selected["name"])
        if strategy is None or selected["type"] != self.child_type:
            raise InvalidCommand("未対応のサブコマンドです。")
        return strategy.execute(context.child(selected))


class CommandDispatcher:
    def __init__(self, strategies: Mapping[str, Strategy]):
        self.strategies = strategies

    def execute(self, context):
        data = normalize_context_menu(context.node)
        strategy = self.strategies.get(data["name"])
        if data["type"] != 1 or strategy is None:
            raise UnsupportedCommand("このコマンドは現在利用できません。")
        return strategy.execute(context.child(data))


class PingStrategy:
    def execute(self, context):
        if context.node.get("options") or "target_id" in context.node:
            raise InvalidCommand("コマンド引数が不正です。")
        return ExecutionPlan(execution_job(context.message), lambda _: "Pong!")
