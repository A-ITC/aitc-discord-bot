"""GatchaStrategy command strategy."""
from ..errors import InvalidCommand


class GatchaStrategy:
    def __init__(self, children):
        self.children = children

    def execute(self, context):
        options = context.node.get("options", [])
        if len(options) != 1 or "target_id" in context.node:
            raise InvalidCommand("サブコマンドを指定してください。")
        node = options[0]
        entry = self.children.get(node["name"])
        if entry is None or node["type"] != entry[0] or "value" in node:
            raise InvalidCommand("未対応のサブコマンドです。")
        # Register/remove are only exposed through message context menus.
        if node["name"] in ("register", "remove") and context.legacy_job is None and context.message["data"]["type"] != 3:
            raise InvalidCommand("メッセージメニューから実行してください。")
        return entry[1].execute(context.child(node))
