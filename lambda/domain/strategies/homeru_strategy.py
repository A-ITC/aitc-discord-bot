"""Request a random compliment; no arguments or administrator role required."""
from domain.services.command_validation import option_names
from domain.value_objects.command import CommandArguments
from domain.services.homeru_rules import draw


class HomeruStrategy:
    posting = False

    def validate(self, options, context):
        option_names(options)
        return CommandArguments()

    def execute(self, arguments, context, execution):
        return draw()
