"""Validate without I/O, then execute after the application acquires a lease."""
from collections.abc import Mapping
from typing import Any, Protocol
from domain.value_objects.command import CommandArguments, CommandContext

class Strategy(Protocol):
    posting: bool
    def validate(self, options: Mapping[str, Any], context: CommandContext) -> CommandArguments: ...
    def execute(self, arguments: CommandArguments, context: CommandContext, execution) -> str | None: ...
