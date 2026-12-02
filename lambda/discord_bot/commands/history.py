"""Safe, stable metadata for every accepted application command."""
from ..config import SNOWFLAKE
from ..interaction_types import command_data
from ..responses import RequestError
from ..valueobjects.application_command_type import ApplicationCommandType
from ..valueobjects.command_option_type import CommandOptionType


def command_action(data):
    data = command_data(data)
    name = data["name"]
    if data["type"] == ApplicationCommandType.MESSAGE and name in ("gatcha register", "gatcha remove"):
        command, sub_command = name.split(" ", 1)
        return {"command": command, "sub_command": sub_command}
    path = []
    options = data.get("options")
    # Only command/subcommand names are durable; never copy arbitrary option values.
    for _ in range(2):
        if not isinstance(options, list) or len(options) != 1:
            break
        option = options[0]
        if (option["type"] not in (CommandOptionType.SUB_COMMAND, CommandOptionType.SUB_COMMAND_GROUP)
                or not isinstance(option.get("name"), str)):
            break
        path.append(option["name"])
        options = option.get("options")
    return {"command": name, "sub_command": " ".join(path)}


def history_job(interaction):
    values = {name: interaction.get(name) for name in ("id", "guild_id", "channel_id")}
    if any(not isinstance(value, str) or not SNOWFLAKE.fullmatch(value) for value in values.values()):
        raise RequestError(400, "invalid_command_context")
    return {**values, "action": command_action(interaction["data"]),
            "timestamp": (int(values["id"]) >> 22) + 1420070400000, "args": {}}


def is_gatcha_post(job):
    action = job["action"]
    return action["command"] == "gatcha" and action["sub_command"] in ("draw", "auto")
