"""Validate without I/O, then execute after the application acquires a lease."""

from __future__ import annotations
from typing import TYPE_CHECKING

from collections.abc import Mapping
from typing import Any, Protocol
from domain.value_objects.command import CommandArguments, CommandContext

if TYPE_CHECKING:
    from ports.execution import CommandExecution


class Strategy(Protocol):
    posting: bool

    def validate(
        self, options: Mapping[str, Any], context: CommandContext
    ) -> CommandArguments: ...
    def execute(
        self,
        arguments: CommandArguments,
        context: CommandContext,
        execution: CommandExecution,
    ) -> str | None: ...
