"""Request a random compliment; no arguments or administrator role required."""

from __future__ import annotations
from typing import TYPE_CHECKING

from domain.services.command_validation import option_names
from domain.value_objects.command import CommandArguments
from domain.services.homeru_rules import draw

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any
    from domain.value_objects.command import CommandContext
    from ports.execution import CommandExecution


class HomeruStrategy:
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
        return draw()
