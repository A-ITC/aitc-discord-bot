"""Strict numeric enums: Python bools/floats must not match Discord integer types."""
from enum import Enum, EnumType


class _IntegerTypeMeta(EnumType):
    def __call__(cls, value):
        if type(value) is not int and type(value) is not cls:
            raise ValueError(f"{cls.__name__} requires an integer")
        return super().__call__(value)


class IntegerType(Enum, metaclass=_IntegerTypeMeta):
    """Preserve value equality within a type without comparing equal to raw integers."""
