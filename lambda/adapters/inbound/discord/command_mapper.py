"""Normalize Discord commands at intake and map flat commands in the worker."""
import math
from dataclasses import dataclass, field

from adapters.inbound.discord.interaction_types import command_data
from adapters.shared.discord.application_command_type import ApplicationCommandType as Type
from adapters.shared.discord.command_option_type import CommandOptionType as Option
from domain.errors import InvalidCommand, UnsupportedCommand
from domain.value_objects.command import Command
from domain.value_objects.command_action import CommandAction


def _segment(name):
    """名前が空白を含まない1〜32文字の文字列であることを検証する。"""
    if (not isinstance(name, str) or not 1 <= len(name) <= 32
            or any(character.isspace() for character in name)):
        raise InvalidCommand("コマンドの階層が不正です。")
    return name


def _option_list(options):
    """引数が25件以内の配列であることを検証する。"""
    if not isinstance(options, list) or len(options) > 25:
        raise InvalidCommand("コマンド引数が不正です。")
    return options


def _option_value(value):
    """引数値が有限のJSONスカラーであることを検証し、そのまま返す。"""
    if (type(value) not in (str, int, float, bool)
            or (type(value) is float and not math.isfinite(value))):
        raise InvalidCommand("引数の型が不正です。")
    return value


def flatten_command_data(value):
    """Discordの階層と引数型を検証し、名前を平坦化して引数の型タグを除く。"""
    data = command_data(value)
    kind, name = data["type"], data.get("name")
    if not isinstance(name, str) or not 1 <= len(name) <= 32:
        raise InvalidCommand("コマンド名が不正です。")
    options = _option_list(data.get("options", []))
    path, branches = [name], []
    if kind == Type.CHAT_INPUT:
        _segment(name)
        for _ in range(2):
            if not any(item["type"] in (Option.SUB_COMMAND, Option.SUB_COMMAND_GROUP) for item in options):
                break
            if len(options) != 1:
                raise InvalidCommand("コマンドの階層が不正です。")
            selected = options[0]
            if "value" in selected:
                raise InvalidCommand("コマンドの階層が不正です。")
            path.append(_segment(selected.get("name")))
            branches.append(selected["type"])
            options = _option_list(selected.get("options", []))
        if tuple(branches) not in ((), (Option.SUB_COMMAND,), (Option.SUB_COMMAND_GROUP, Option.SUB_COMMAND)):
            raise InvalidCommand("コマンドの階層が不正です。")
    expected = {
        Option.STRING: (str,),
        Option.INTEGER: (int,),
        Option.BOOLEAN: (bool,),
        Option.USER: (str,),
        Option.CHANNEL: (str,),
        Option.ROLE: (str,),
        Option.MENTIONABLE: (str,),
        Option.NUMBER: (int, float),
        Option.ATTACHMENT: (str,),
    }
    arguments, names = [], set()
    for option in options:
        argument = _segment(option.get("name"))
        option_type = option["type"]
        if argument in names or "options" in option or "value" not in option or option_type not in expected:
            raise InvalidCommand("コマンド引数が不正です。")
        value = _option_value(option["value"])
        if type(value) not in expected[option_type]:
            raise InvalidCommand("引数の型が不正です。")
        names.add(argument)
        arguments.append({
            "name": argument,
            "value": value,
        })
    result = {
        "type": kind.value,
        "name": " ".join(path),
    }
    if "options" in data:
        result["options"] = arguments
    if "target_id" in data:
        if not isinstance(data["target_id"], str):
            raise InvalidCommand("対象IDが不正です。")
        result["target_id"] = data["target_id"]
    return result


def flat_command_data(value):
    """平坦なSQSコマンドの形式を検証し、データのコピーを返す。"""
    if not isinstance(value, dict) or not {
        "type",
        "name",
    } <= set(value):
        raise ValueError("Invalid command data")
    if set(value) - {
        "type",
        "name",
        "options",
        "target_id",
    } or type(value["type"]) is not int:
        raise ValueError("Unexpected command data")
    kind, name = Type(value["type"]), value["name"]
    if kind == Type.CHAT_INPUT:
        if not isinstance(name, str) or not 1 <= len(name.split(" ")) <= 3:
            raise ValueError("Invalid command name")
        for segment in name.split(" "):
            _segment(segment)
    elif not isinstance(name, str) or not 1 <= len(name) <= 32:
        raise ValueError("Invalid command name")
    names = set()
    for option in _option_list(value.get("options", [])):
        if not isinstance(option, dict) or set(option) != {
            "name",
            "value",
        }:
            raise ValueError("Unexpected command option")
        argument = _segment(option["name"])
        if argument in names:
            raise ValueError("Duplicate command option")
        names.add(argument)
        _option_value(option["value"])
    if "target_id" in value and not isinstance(value["target_id"], str):
        raise ValueError("Invalid target ID")
    return dict(value)


@dataclass(frozen=True)
class CommandMapping:
    """不正な業務引数でも、値を含まない監査用の操作情報は返す。"""
    action: CommandAction
    command: Command | None = field(default=None, repr=False)
    failure: InvalidCommand | None = field(default=None, repr=False)
    message_menu: bool = False


def command_action(data) -> CommandAction:
    """平坦なコマンド名から履歴用のコマンド名とサブコマンド名を取り出す。"""
    name = data["name"]
    if Type(data["type"]) == Type.CHAT_INPUT or (
            Type(data["type"]) == Type.MESSAGE and name in ("gatcha register", "gatcha remove")):
        command, _, sub_command = name.partition(" ")
        return CommandAction(command, sub_command)
    return CommandAction(name, "")


def map_command(data) -> CommandMapping:
    """平坦なデータを実行用コマンドへ変換し、操作情報と変換エラーをまとめる。"""
    data = flat_command_data(data)
    action = command_action(data)
    menu = Type(data["type"]) == Type.MESSAGE
    try:
        command = _command(data)
    except InvalidCommand as error:
        return CommandMapping(action, failure=error, message_menu=menu)
    return CommandMapping(action, command, message_menu=menu)


def to_command(data) -> Command:
    """変換済みの実行用コマンドを返し、変換に失敗した場合は例外を送出する。"""
    mapped = map_command(data)
    if mapped.failure is not None:
        raise mapped.failure
    return mapped.command


def _command(data) -> Command:
    """コマンド種別に応じて実行用の名前と引数を組み立てる。"""
    kind = Type(data["type"])
    if kind == Type.MESSAGE:
        if data["name"] not in ("gatcha register", "gatcha remove"):
            raise UnsupportedCommand("このコマンドは現在利用できません。")
        if data.get("options") or "target_id" not in data:
            raise InvalidCommand("コマンド引数が不正です。")
        return Command(data["name"], {"message_id": data["target_id"]})
    if kind != Type.CHAT_INPUT:
        raise UnsupportedCommand("このコマンドは現在利用できません。")
    if "target_id" in data:
        raise InvalidCommand("コマンド引数が不正です。")
    return Command(data["name"], {option["name"]: option["value"] for option in data.get("options", [])})
