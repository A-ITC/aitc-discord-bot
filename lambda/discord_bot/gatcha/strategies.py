"""Gatcha leaf validation and business operations; registration lives in bootstrap."""
from dataclasses import dataclass

from ..commands.strategy import BranchStrategy, ExecutionPlan
from ..commands.messages import execution_job
from ..valueobjects.command_option_type import CommandOptionType
from .command_parser import option_map, require_management_role, selected_source, timer_arguments
from .domain import snowflake
from .errors import InvalidCommand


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


class GatchaChannelGroupStrategy(BranchStrategy):
    pass


class GatchaTimerGroupStrategy(BranchStrategy):
    pass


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


class GatchaDrawStrategy(GatchaLeafStrategy):
    posting = True

    def arguments(self, context, source):
        options = leaf_options(context, {"server"})
        selected_source({name: {**item, "type": CommandOptionType(item["type"])} for name, item in options.items()}, source)
        return {}

    def perform(self, job, execution):
        self.operation.deliver(job, execution)


class GatchaChannelAddStrategy(GatchaLeafStrategy):
    pass


class GatchaChannelRemoveStrategy(GatchaLeafStrategy):
    pass


class GatchaRegisterStrategy(GatchaLeafStrategy):
    def arguments(self, context, source):
        super().arguments(context, source)
        data = context.message["data"]
        if data.get("options"):
            raise InvalidCommand("コマンド引数が不正です。")
        return {"message_id": snowflake(data.get("target_id"))}


class GatchaRemoveStrategy(GatchaRegisterStrategy):
    pass


class GatchaTimerConfigStrategy(GatchaLeafStrategy):
    def arguments(self, context, source):
        options = leaf_options(context, {"guild", "channel", "day", "hour", "server"})
        typed = {name: {**item, "type": CommandOptionType(item["type"])} for name, item in options.items()}
        selected_source(typed, source)
        typed.pop("server", None)
        return timer_arguments("timer config", typed, self.guild_ids)


class GatchaTimerRemoveStrategy(GatchaLeafStrategy):
    def arguments(self, context, source):
        options = leaf_options(context, {"guild"})
        return timer_arguments("timer remove", {name: {**item, "type": CommandOptionType(item["type"])}
                                               for name, item in options.items()}, self.guild_ids)
