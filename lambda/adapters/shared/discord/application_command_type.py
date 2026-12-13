"""Discord application command data.type values."""
from adapters.shared.discord._integer_type import IntegerType


class ApplicationCommandType(IntegerType):
    """Discordアプリケーションコマンドの種類を表す。
    チャット入力・ユーザー対象・メッセージ対象などの数値を定義する。
    入力境界で整数から変換し、Interaction自体の種別と区別する。"""
    CHAT_INPUT = 1
    USER = 2
    MESSAGE = 3
    PRIMARY_ENTRY_POINT = 4
