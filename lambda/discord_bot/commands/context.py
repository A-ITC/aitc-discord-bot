"""Context and execution plan shared by command strategies."""
from collections.abc import Callable
from dataclasses import dataclass, replace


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
