"""GatchaTimerRemoveStrategy command strategy."""
from ...valueobjects.command_option_type import CommandOptionType
from ..command_parser import timer_arguments
from .gatcha_leaf_strategy import GatchaLeafStrategy, leaf_options


class GatchaTimerRemoveStrategy(GatchaLeafStrategy):
    def arguments(self, context, source):
        options = leaf_options(context, {"guild"})
        return timer_arguments("timer remove", {name: {**item, "type": CommandOptionType(item["type"])}
                                               for name, item in options.items()}, self.guild_ids)
