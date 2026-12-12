"""Convert Discord command structure to a flat domain command in the worker."""
from domain.errors import InvalidCommand, UnsupportedCommand
from domain.value_objects.command import Command
from adapters.shared.discord.application_command_type import ApplicationCommandType as Type
from adapters.shared.discord.command_option_type import CommandOptionType as Option


def _segment(name):
    if not isinstance(name, str) or not name or any(character.isspace() for character in name):
        raise InvalidCommand("コマンドの階層が不正です。")
    return name


def to_command(data) -> Command:
    kind = Type(data["type"])
    if kind == Type.MESSAGE:
        if data["name"] not in ("gatcha register", "gatcha remove"):
            raise UnsupportedCommand("このコマンドは現在利用できません。")
        if data.get("options") or "target_id" not in data:
            raise InvalidCommand("コマンド引数が不正です。")
        return Command(data["name"], {"message_id": data["target_id"]})
    if kind != Type.CHAT_INPUT:
        raise UnsupportedCommand("このコマンドは現在利用できません。")
    if "target_id" in data or "value" in data:
        raise InvalidCommand("コマンド引数が不正です。")
    path = [_segment(data["name"])]
    options = data.get("options", [])
    # A slash command has either arguments, a subcommand, or a group/subcommand.
    if any(Option(item["type"]) in (Option.SUB_COMMAND, Option.SUB_COMMAND_GROUP) for item in options):
        if len(options) != 1:
            raise InvalidCommand("サブコマンドを一つ指定してください。")
        selected = options[0]
        if "value" in selected:
            raise InvalidCommand("コマンドの階層が不正です。")
        path.append(_segment(selected["name"]))
        options = selected.get("options", [])
        if Option(selected["type"]) == Option.SUB_COMMAND_GROUP:
            if len(options) != 1 or Option(options[0]["type"]) != Option.SUB_COMMAND:
                raise InvalidCommand("サブコマンドを一つ指定してください。")
            selected = options[0]
            if "value" in selected:
                raise InvalidCommand("コマンドの階層が不正です。")
            path.append(_segment(selected["name"]))
            options = selected.get("options", [])
    values = {}
    for option in options:
        name = _segment(option["name"])
        if (name in values or "options" in option or "value" not in option
                or Option(option["type"]) in (Option.SUB_COMMAND, Option.SUB_COMMAND_GROUP)):
            raise InvalidCommand("コマンド引数が不正です。")
        # Check protocol consistency before dropping the Discord type tag. The
        # selected strategy still owns each argument's business type and range.
        value, kind = option["value"], Option(option["type"])
        expected = {
            Option.STRING: (str,), Option.INTEGER: (int,), Option.BOOLEAN: (bool,),
            Option.USER: (str,), Option.CHANNEL: (str,), Option.ROLE: (str,),
            Option.MENTIONABLE: (str,), Option.NUMBER: (int, float), Option.ATTACHMENT: (str,),
        }[kind]
        if type(value) not in expected:
            raise InvalidCommand("引数の型が不正です。")
        values[name] = value
    return Command(" ".join(path), values)
