"""Common command strategy contract."""
from typing import Protocol

from .context import CommandContext, ExecutionPlan


class Strategy(Protocol):
    def execute(self, context: CommandContext) -> ExecutionPlan: ...
