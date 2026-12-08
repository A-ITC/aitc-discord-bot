"""GatchaLeafStrategy command strategy."""
from dataclasses import dataclass

from ...commands.context import ExecutionPlan
from ...commands.messages import execution_job
from ..command_parser import option_map, require_management_role
from ..errors import InvalidCommand


@dataclass
class GatchaLeafStrategy:
    source_guild: object
    guild_ids: set[str]
    operation: object

    def source(self):
        return self.source_guild() if callable(self.source_guild) else self.source_guild

    def arguments(self, context, source):
        if context.node.get("options"):
            raise InvalidCommand("コマンド引数が不正です。")
        return {}

    def execute(self, context):
        if context.legacy_job is not None:
            job = context.legacy_job
            if not self.posting and job["guild_id"] != self.source():
                raise InvalidCommand("管理操作はAITCサーバーで実行してください。")
        else:
            source = self.source()
            if not self.posting:
                require_management_role({"guild_id": context.message["guild_id"],
                    "member": {"roles": context.message["roles"]}}, source)
            if "value" in context.node:
                raise InvalidCommand("コマンド引数が不正です。")
            args = self.arguments(context, source)
            job = {**execution_job(context.message), "source_guild_id": source, "args": args}
        return ExecutionPlan(job, lambda execution: self.perform(job, execution), posting=self.posting)

    posting = False

    def perform(self, job, execution):
        return self.operation.execute(job)


def leaf_options(context, allowed):
    values = context.node.get("options", [])
    for item in values:
        if "options" in item or "value" not in item or item["type"] in (1, 2):
            raise InvalidCommand("コマンド引数が不正です。")
    return option_map(values, allowed)
