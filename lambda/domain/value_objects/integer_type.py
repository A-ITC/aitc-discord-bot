"""整数だけから生成できる数値種別を定義する。"""

from enum import Enum, EnumType


class _IntegerTypeMeta(EnumType):
    """整数または変換先のEnumのメンバーだけを受け付ける。"""

    def __call__(cls, value: object):
        """boolやfloatによる種別の暗黙変換を拒否する。"""
        if type(value) is not int and type(value) is not cls:
            raise ValueError(f"{cls.__name__} requires an integer")
        return super().__call__(value)


class IntegerType(Enum, metaclass=_IntegerTypeMeta):
    """Discordのコマンドやコンポーネントの種別を整数から変換するEnumの基底型。"""
