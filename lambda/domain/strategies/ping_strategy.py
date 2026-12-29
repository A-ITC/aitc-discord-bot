"""Ping has no arguments or gatcha dependencies."""

from __future__ import annotations
from typing import TYPE_CHECKING

from domain.services.command_validation import option_names
from domain.value_objects.command import CommandArguments

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any
    from domain.value_objects.command import CommandContext
    from ports.execution import CommandExecution


class PingStrategy:
    posting = False

    def validate(self, options: Mapping[str, Any], context: CommandContext):
        """コマンドの引数と実行条件を検証する。"""
        option_names(options)
        return CommandArguments()

    def execute(
        self,
        arguments: CommandArguments,
        context: CommandContext,
        execution: CommandExecution,
    ):
        """検証済みの入力に従って処理を実行する。"""
        return "Pong!"
