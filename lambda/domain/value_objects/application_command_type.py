"""アプリケーションコマンドの数値種別を定義する。"""

from domain.value_objects.integer_type import IntegerType


class ApplicationCommandType(IntegerType):
    """Discordのアプリケーションコマンドの種別を表す。

    受付時の入力検証と実行用コマンドへの変換に使う。"""

    # 実行対象はスラッシュコマンドと、作品の登録・解除用のメッセージメニュー。
    CHAT_INPUT = 1
    USER = 2
    MESSAGE = 3
    PRIMARY_ENTRY_POINT = 4
