"""Discord message and modal component.type values."""

from adapters.shared.discord._integer_type import IntegerType


class ComponentType(IntegerType):
    """Discordのメッセージやモーダルを構成する部品の種類を表す。
    Container・Section・ボタン・表示用テキストなどの数値を定義する。
    描画中は型を保持し、HTTP送信時のJSON化で整数へ変換する。"""

    ACTION_ROW = 1
    BUTTON = 2
    STRING_SELECT = 3
    TEXT_INPUT = 4
    USER_SELECT = 5
    ROLE_SELECT = 6
    MENTIONABLE_SELECT = 7
    CHANNEL_SELECT = 8
    SECTION = 9
    TEXT_DISPLAY = 10
    THUMBNAIL = 11
    MEDIA_GALLERY = 12
    FILE = 13
    SEPARATOR = 14
    CONTAINER = 17
    LABEL = 18
    FILE_UPLOAD = 19
    RADIO_GROUP = 21
    CHECKBOX_GROUP = 22
    CHECKBOX = 23
