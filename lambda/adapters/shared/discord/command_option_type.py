"""Discord application command option.type values."""

from adapters.shared.discord._integer_type import IntegerType


class CommandOptionType(IntegerType):
    """Discordのコマンド引数に指定される種類を表す。
    サブコマンド・グループ・文字列・整数などの数値を定義する。
    引数の構造と値の型を検証するときに使用する。"""

    SUB_COMMAND = 1
    SUB_COMMAND_GROUP = 2
    STRING = 3
    INTEGER = 4
    BOOLEAN = 5
    USER = 6
    CHANNEL = 7
    ROLE = 8
    MENTIONABLE = 9
    NUMBER = 10
    ATTACHMENT = 11
