"""Select a peer strategy by exact command name, without prefix matching."""

from collections.abc import Mapping
from domain.errors import UnsupportedCommand
from .strategy import Strategy


class CommandDispatcher:
    def __init__(self, strategies: Mapping[str, Strategy]):
        self.strategies = dict(strategies)

    def select(self, name: str) -> Strategy:
        strategy = self.strategies.get(name)
        if strategy is None:
            raise UnsupportedCommand("このコマンドは現在利用できません。")
        return strategy
