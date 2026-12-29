"""Normalize Discord commands at intake and map flat commands in the worker."""

from dataclasses import dataclass, field
from typing import Any

from application.dto.command_request import CommandData
from application.messages.command_message import CommandMessage
from adapters.inbound.discord.interaction_types import command_data
from adapters.shared.discord.application_command_type import (
    ApplicationCommandType as Type,
)
from adapters.shared.discord.command_option_type import CommandOptionType as Option
from domain.errors import InvalidCommand, UnsupportedCommand
from domain.value_objects.command import Command
from domain.value_objects.command_action import CommandAction


def _segment(name: object) -> str:
    """名前が空白を含まない1〜32文字の文字列であることを検証する。"""
    return CommandMessage.validate_segment(name)


def _option_list(options: object) -> list[Any]:
    """引数が25件以内の配列であることを検証する。"""
    # 1. 引数のコンテナ型と件数を確認し、処理可能な配列だけを返す。
    if not isinstance(options, list) or len(options) > 25:
        raise InvalidCommand("コマンド引数が不正です。")
    return options


def _option_value(value: object) -> str | int | float | bool:
    """引数値が有限のJSONスカラーであることを検証し、そのまま返す。"""
    return CommandMessage.validate_option_value(value)


def flatten_command_data(value: object) -> CommandData:
    """Discordの階層と引数型を検証し、平坦な名前と引数辞書へ変換する。"""
    # 1. コマンド種別をEnumへ変換し、コマンド名と引数配列を検証する。
    data = command_data(value)
    kind, name = data["type"], data.get("name")
    if not isinstance(name, str) or not 1 <= len(name) <= 32:
        raise InvalidCommand("コマンド名が不正です。")
    options = _option_list(data.get("options", []))
    # 2. Slash Commandのグループとサブコマンドをたどり、許可された階層だけを受け付ける。
    path, branches = [name], []
    if kind == Type.CHAT_INPUT:
        _segment(name)
        for _ in range(2):
            if not any(
                item["type"] in (Option.SUB_COMMAND, Option.SUB_COMMAND_GROUP)
                for item in options
            ):
                break
            if len(options) != 1:
                raise InvalidCommand("コマンドの階層が不正です。")
            selected = options[0]
            if "value" in selected:
                raise InvalidCommand("コマンドの階層が不正です。")
            path.append(_segment(selected.get("name")))
            branches.append(selected["type"])
            options = _option_list(selected.get("options", []))
        if tuple(branches) not in (
            (),
            (Option.SUB_COMMAND,),
            (Option.SUB_COMMAND_GROUP, Option.SUB_COMMAND),
        ):
            raise InvalidCommand("コマンドの階層が不正です。")
    # 3. Discordの引数種別ごとに、受け付けるPythonの値型を定義する。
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
    # 4. 引数名の重複・入れ子・型の不一致を拒否し、名前から値への辞書に変換する。
    arguments = {}
    for option in options:
        argument = _segment(option.get("name"))
        option_type = option["type"]
        if (
            argument in arguments
            or "options" in option
            or "value" not in option
            or option_type not in expected
        ):
            raise InvalidCommand("コマンド引数が不正です。")
        value = _option_value(option["value"])
        if type(value) not in expected[option_type]:
            raise InvalidCommand("引数の型が不正です。")
        arguments[argument] = value
    # 5. コマンドの階層を空白区切りの名前へまとめ、型タグと引数辞書を保持する。
    result = {
        "type": kind.value,
        "name": " ".join(path),
        "options": arguments,
    }
    # 6. コンテキストメニューの対象IDがあれば、文字列として検証して引き継ぐ。
    if "target_id" in data:
        if not isinstance(data["target_id"], str):
            raise InvalidCommand("対象IDが不正です。")
        result["target_id"] = data["target_id"]
    return result


def flat_command_data(value: object) -> CommandData:
    """平坦なSQSコマンドの形式を検証し、データのコピーを返す。"""
    return CommandMessage.validate_data(value)


@dataclass(frozen=True)
class CommandMapping:
    """不正な業務引数でも、値を含まない監査用の操作情報は返す。"""

    action: CommandAction
    command: Command | None = field(default=None, repr=False)
    failure: InvalidCommand | None = field(default=None, repr=False)
    message_menu: bool = False


def command_action(data: CommandData) -> CommandAction:
    """平坦なコマンド名から履歴用のコマンド名とサブコマンド名を取り出す。"""
    # 1. Slash Commandとgatchaのメニュー名は、先頭の名前と残りの階層へ分ける。
    name = data["name"]
    if Type(data["type"]) == Type.CHAT_INPUT or (
        Type(data["type"]) == Type.MESSAGE
        and name in ("gatcha register", "gatcha remove")
    ):
        command, _, sub_command = name.partition(" ")
        return CommandAction(command, sub_command)
    # 2. その他のメニューは、名前全体を一つの監査用コマンド名として扱う。
    return CommandAction(name, "")


def map_command(data: object) -> CommandMapping:
    """平坦なデータを実行用コマンドへ変換し、操作情報と変換エラーをまとめる。"""
    # 1. 平坦な入力を検証し、監査用操作情報とメッセージメニューの判定を用意する。
    data = flat_command_data(data)
    action = command_action(data)
    menu = Type(data["type"]) == Type.MESSAGE
    # 2. 業務コマンドへ変換し、入力拒否時も監査情報を残した結果を返す。
    try:
        command = _command(data)
    except InvalidCommand as error:
        return CommandMapping(action, failure=error, message_menu=menu)
    return CommandMapping(action, command, message_menu=menu)


def to_command(data: object) -> Command:
    """変換済みの実行用コマンドを返し、変換に失敗した場合は例外を送出する。"""
    # 1. 変換結果に保持された入力エラーを送出し、成功時だけ業務コマンドを返す。
    mapped = map_command(data)
    if mapped.failure is not None:
        raise mapped.failure
    return mapped.command


def _command(data: CommandData) -> Command:
    """コマンド種別に応じて実行用の名前と引数を組み立てる。"""
    # 1. 対応するメッセージメニューの対象IDを、業務引数のmessage_idへ変換する。
    kind = Type(data["type"])
    if kind == Type.MESSAGE:
        if data["name"] not in ("gatcha register", "gatcha remove"):
            raise UnsupportedCommand("このコマンドは現在利用できません。")
        if data["options"] or "target_id" not in data:
            raise InvalidCommand("コマンド引数が不正です。")
        return Command(data["name"], {"message_id": data["target_id"]})
    # 2. 残りはSlash Commandだけを受け付け、メニュー用の対象IDを拒否する。
    if kind != Type.CHAT_INPUT:
        raise UnsupportedCommand("このコマンドは現在利用できません。")
    if "target_id" in data:
        raise InvalidCommand("コマンド引数が不正です。")
    # 3. 検証済みのコマンド名と引数のコピーから業務コマンドを生成する。
    return Command(data["name"], dict(data["options"]))
