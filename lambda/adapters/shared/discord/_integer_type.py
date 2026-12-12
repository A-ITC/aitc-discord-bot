"""Strict numeric enums: Python bools/floats must not match Discord integer types."""
from enum import Enum, EnumType


class _IntegerTypeMeta(EnumType):
    """Discordの数値種別を厳密に生成するためのメタクラス。
    整数または同じEnum型の値だけを受け付ける。
    boolやfloatが数値の一致だけで種別として通ることを防ぐ。"""
    def __call__(cls, value):
        if type(value) is not int and type(value) is not cls:
            raise ValueError(f"{cls.__name__} requires an integer")
        return super().__call__(value)


class IntegerType(Enum, metaclass=_IntegerTypeMeta):
    """Discordの数値種別に共通する厳密なEnumの基底型。
    同じ型の値同士で比較し、生の整数や別の種別と区別する。
    各プロトコル種別はこの型を継承し、定義済みの値を列挙する。"""
