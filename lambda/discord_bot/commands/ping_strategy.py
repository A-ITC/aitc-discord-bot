"""Plan the private response to ping."""
from ..gatcha.errors import InvalidCommand
from .context import ExecutionPlan
from .messages import execution_job


class PingStrategy:
    def execute(self, context):
        if context.node.get("options") or "target_id" in context.node:
            raise InvalidCommand("コマンド引数が不正です。")
        return ExecutionPlan(execution_job(context.message), lambda _: "Pong!")
