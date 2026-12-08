"""GatchaDrawStrategy command strategy."""
from ...valueobjects.command_option_type import CommandOptionType
from ..command_parser import selected_source
from .gatcha_leaf_strategy import GatchaLeafStrategy, leaf_options


class GatchaDrawStrategy(GatchaLeafStrategy):
    posting = True

    def arguments(self, context, source):
        options = leaf_options(context, {"server"})
        selected_source({name: {**item, "type": CommandOptionType(item["type"])} for name, item in options.items()}, source)
        return {}

    def perform(self, job, execution):
        self.operation.deliver(job, execution)
