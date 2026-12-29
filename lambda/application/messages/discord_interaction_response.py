"""Discordのインタラクション応答に使う種別とフラグを定義する。"""

from typing import Final

from domain.value_objects.integer_type import IntegerType


class InteractionCallbackType(IntegerType):
    """Discordに返すインタラクション応答の種別を表す。"""

    PONG = 1
    CHANNEL_MESSAGE_WITH_SOURCE = 4
    DEFERRED_CHANNEL_MESSAGE_WITH_SOURCE = 5
    MODAL = 9


# 応答をインタラクションの実行者にだけ表示する。
EPHEMERAL: Final[int] = 1 << 6
