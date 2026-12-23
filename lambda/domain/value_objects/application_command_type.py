"""アプリケーションコマンドの数値種別を定義する。"""
from domain.value_objects.integer_type import IntegerType


class ApplicationCommandType(IntegerType):
    """チャット入力・ユーザー対象・メッセージ対象の種別を表す。"""

    CHAT_INPUT = 1
    USER = 2
    MESSAGE = 3
    PRIMARY_ENTRY_POINT = 4
