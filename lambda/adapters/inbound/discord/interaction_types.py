"""Convert incoming protocol types to value objects without mutating wire data."""

from typing import Any

from adapters.shared.discord.application_command_type import ApplicationCommandType
from adapters.shared.discord.command_option_type import CommandOptionType
from adapters.shared.discord.interaction_type import InteractionType


def command_options(options: object) -> list[dict[str, Any]]:
    """引数の配列を再帰的にたどり、各typeをCommandOptionTypeへ変換する。"""
    # 1. 引数全体が配列であることを確認し、変換結果の格納先を用意する。
    if not isinstance(options, list):
        raise ValueError("invalid_options")
    result = []
    for option in options:
        # 2. 各引数が辞書であることを確認し、typeをEnumへ変換したコピーを作る。
        if not isinstance(option, dict):
            raise ValueError("invalid_options")
        try:
            converted = {
                **option,
                "type": CommandOptionType(option.get("type")),
            }
        except ValueError:
            raise ValueError("invalid_options") from None
        # 3. 子の引数があれば再帰的に変換し、入力を変更せずに結果へ追加する。
        if "options" in option:
            converted["options"] = command_options(option["options"])
        result.append(converted)
    return result


def command_data(data: object) -> dict[str, Any]:
    """コマンドのtypeをApplicationCommandTypeへ変換し、引数の型も変換する。"""
    # 1. コマンド情報の形式を確認し、typeをEnumへ変換したコピーを作る。
    if not isinstance(data, dict):
        raise ValueError("invalid_command")
    try:
        converted = {
            **data,
            "type": ApplicationCommandType(data.get("type")),
        }
    except ValueError:
        raise ValueError("invalid_command") from None
    # 2. 引数配列がある場合は子階層のtypeも変換して返す。
    if "options" in data:
        converted["options"] = command_options(data["options"])
    return converted


def interaction_types(interaction: object) -> dict[str, Any]:
    """InteractionのtypeをInteractionTypeへ変換し、必要に応じてdataも変換する。"""
    # 1. 受信内容が辞書であることを確認し、InteractionのtypeをEnumへ変換する。
    if not isinstance(interaction, dict):
        raise ValueError("invalid_interaction")
    try:
        converted = {
            **interaction,
            "type": InteractionType(interaction.get("type")),
        }
    except ValueError:
        raise ValueError("invalid_interaction") from None
    # 2. コマンドと入力候補要求だけは、data内のコマンド種別と引数種別も変換する。
    if converted["type"] in (
        InteractionType.APPLICATION_COMMAND,
        InteractionType.APPLICATION_COMMAND_AUTOCOMPLETE,
    ):
        converted["data"] = command_data(interaction.get("data"))
    return converted
