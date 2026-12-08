"""GatchaTimerConfigStrategy command strategy."""
from ...valueobjects.command_option_type import CommandOptionType
from ..command_parser import selected_source, timer_arguments
from .gatcha_leaf_strategy import GatchaLeafStrategy, leaf_options


class GatchaTimerConfigStrategy(GatchaLeafStrategy):
    def arguments(self, context, source):
        options = leaf_options(context, {"guild", "channel", "day", "hour", "server"})
        typed = {name: {**item, "type": CommandOptionType(item["type"])} for name, item in options.items()}
        selected_source(typed, source)
        typed.pop("server", None)
        return timer_arguments("timer config", typed, self.guild_ids)
