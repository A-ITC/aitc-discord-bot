"""Shared validation and delegation for a command branch."""
from collections.abc import Mapping

from ..gatcha.errors import InvalidCommand
from .strategy import Strategy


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
