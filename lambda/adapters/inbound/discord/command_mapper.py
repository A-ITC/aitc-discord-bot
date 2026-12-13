"""Convert Discord command structure to a flat domain command in the worker."""
from dataclasses import dataclass, field
from domain.errors import InvalidCommand, UnsupportedCommand
from domain.value_objects.command import Command
from domain.value_objects.command_action import CommandAction
from adapters.shared.discord.application_command_type import ApplicationCommandType as Type
from adapters.shared.discord.command_option_type import CommandOptionType as Option


def _segment(name):
    if not isinstance(name, str) or not name or any(character.isspace() for character in name):
        raise InvalidCommand("コマンドの階層が不正です。")
    return name


@dataclass(frozen=True)
class CommandMapping:
    """不正な引数でも、値を含まない監査用の操作情報は返す。"""
    action: CommandAction
    command: Command | None = field(default=None, repr=False)
    failure: InvalidCommand | None = field(default=None, repr=False)
    message_menu: bool = False


@dataclass(frozen=True)
class _Route:
    action: CommandAction
    path: tuple[str, ...]
    options: list = field(repr=False)
    branches: tuple[Option, ...] = ()
    invalid: bool = False


def _route(data) -> _Route:
    """階層を一度たどり、実行経路と監査情報の両方を作る。"""
    name, path, branches = data["name"], [], []
    options = data.get("options", [])
    invalid = False
    for _ in range(2):
        has_branch = any(Option(item["type"]) in (Option.SUB_COMMAND, Option.SUB_COMMAND_GROUP) for item in options)
        if not has_branch:
            break
        if len(options) != 1:
            invalid = True
            break
        selected = options[0]
        if not isinstance(selected.get("name"), str):
            invalid = True
            break
        branches.append(Option(selected["type"]))
        path.append(selected["name"])
        invalid = invalid or "value" in selected
        options = selected.get("options", [])
    action = CommandAction(name, " ".join(path))
    if Type(data["type"]) == Type.MESSAGE and name in ("gatcha register", "gatcha remove"):
        action = CommandAction(*name.split(" ", 1))
    return _Route(action, (name, *path), options, tuple(branches), invalid)


def command_action(data) -> CommandAction:
    return _route(data).action


def map_command(data) -> CommandMapping:
    route = _route(data)
    menu = Type(data["type"]) == Type.MESSAGE
    try:
        command = _command(data, route)
    except InvalidCommand as error:
        return CommandMapping(route.action, failure=error, message_menu=menu)
    return CommandMapping(route.action, command, message_menu=menu)


def to_command(data) -> Command:
    mapped = map_command(data)
    if mapped.failure is not None:
        raise mapped.failure
    return mapped.command


def _command(data, route) -> Command:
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
    if route.invalid or route.branches not in ((), (Option.SUB_COMMAND,), (Option.SUB_COMMAND_GROUP, Option.SUB_COMMAND)):
        raise InvalidCommand("コマンドの階層が不正です。")
    path = [_segment(name) for name in route.path]
    options = route.options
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
