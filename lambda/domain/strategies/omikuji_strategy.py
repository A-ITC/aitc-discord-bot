"""引数なしのおみくじコマンドを実行する。"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from domain.services.command_validation import option_names
from domain.services.omikuji_rules import draw
from domain.value_objects.command import CommandArguments

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

    from domain.value_objects.command import CommandContext
    from ports.execution import CommandExecution


class OmikujiStrategy:
    """おみくじを抽選して通知に渡す。"""

    posting = False

    def validate(
        self, options: Mapping[str, Any], context: CommandContext
    ) -> CommandArguments:
        """コマンドに引数が指定されていないことを確認する。"""
        option_names(options)
        return CommandArguments()

    def execute(
        self,
        arguments: CommandArguments,
        context: CommandContext,
        execution: CommandExecution,
    ) -> str:
        """おみくじを一回引いて保存用の結果を返す。"""
        return replace(
            draw(), actor=context.actor, timestamp=context.timestamp // 1000
        ).to_json()
