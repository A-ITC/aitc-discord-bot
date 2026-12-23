"""整数だけから生成できる数値種別を定義する。"""
from enum import Enum, EnumType


class _IntegerTypeMeta(EnumType):
    """整数と同じEnum型だけを受け付ける。"""

    def __call__(cls, value: object):
        """boolやfloatによる種別の暗黙変換を拒否する。"""
        if type(value) is not int and type(value) is not cls:
            raise ValueError(f"{cls.__name__} requires an integer")
        return super().__call__(value)


class IntegerType(Enum, metaclass=_IntegerTypeMeta):
    """整数の型を厳密に検証するEnumの基底型。"""
