"""Select a top-level command strategy."""
from collections.abc import Mapping

from ..gatcha.errors import InvalidCommand
from .messages import normalize_context_menu
from .strategy import Strategy


class UnsupportedCommand(InvalidCommand):
    pass


class CommandDispatcher:
    def __init__(self, strategies: Mapping[str, Strategy]):
        self.strategies = strategies

    def execute(self, context):
        data = normalize_context_menu(context.node)
        strategy = self.strategies.get(data["name"])
        if data["type"] != 1 or strategy is None:
            raise UnsupportedCommand("このコマンドは現在利用できません。")
        return strategy.execute(context.child(data))
