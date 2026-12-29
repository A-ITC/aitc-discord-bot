"""Discord Interaction.type values."""

from adapters.shared.discord._integer_type import IntegerType


class InteractionType(IntegerType):
    """Discordから届くInteractionの種類を表す。
    PING・コマンド実行・コンポーネント操作などの数値を定義する。
    入力境界で変換し、処理の振り分けに使用する。"""

    PING = 1
    APPLICATION_COMMAND = 2
    MESSAGE_COMPONENT = 3
    APPLICATION_COMMAND_AUTOCOMPLETE = 4
    MODAL_SUBMIT = 5
