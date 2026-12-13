"""Convert incoming protocol types to value objects without mutating wire data."""
from adapters.shared.discord.application_command_type import ApplicationCommandType
from adapters.shared.discord.command_option_type import CommandOptionType
from adapters.shared.discord.interaction_type import InteractionType


def command_options(options):
    """引数の配列を再帰的にたどり、各typeをCommandOptionTypeへ変換する。"""
    if not isinstance(options, list):
        raise ValueError("invalid_options")
    result = []
    for option in options:
        if not isinstance(option, dict):
            raise ValueError("invalid_options")
        try:
            converted = {
                **option,
                "type": CommandOptionType(option.get("type")),
            }
        except ValueError:
            raise ValueError("invalid_options") from None
        if "options" in option:
            converted["options"] = command_options(option["options"])
        result.append(converted)
    return result


def command_data(data):
    """コマンドのtypeをApplicationCommandTypeへ変換し、引数の型も変換する。"""
    if not isinstance(data, dict):
        raise ValueError("invalid_command")
    try:
        converted = {
            **data,
            "type": ApplicationCommandType(data.get("type")),
        }
    except ValueError:
        raise ValueError("invalid_command") from None
    if "options" in data:
        converted["options"] = command_options(data["options"])
    return converted


def interaction_types(interaction):
    """InteractionのtypeをInteractionTypeへ変換し、必要に応じてdataも変換する。"""
    if not isinstance(interaction, dict):
        raise ValueError("invalid_interaction")
    try:
        converted = {
            **interaction,
            "type": InteractionType(interaction.get("type")),
        }
    except ValueError:
        raise ValueError("invalid_interaction") from None
    if converted["type"] in (InteractionType.APPLICATION_COMMAND, InteractionType.APPLICATION_COMMAND_AUTOCOMPLETE):
        converted["data"] = command_data(interaction.get("data"))
    return converted
