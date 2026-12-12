"""Ping has no arguments or gatcha dependencies."""
from domain.services.command_validation import option_names
from domain.value_objects.command import CommandArguments

class PingStrategy:
    posting = False

    def validate(self, options, context):
        option_names(options)
        return CommandArguments()

    def execute(self, arguments, context, execution):
        return "Pong!"
