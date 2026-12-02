"""Discord application command data.type values."""
from ._integer_type import IntegerType


class ApplicationCommandType(IntegerType):
    CHAT_INPUT = 1
    USER = 2
    MESSAGE = 3
    PRIMARY_ENTRY_POINT = 4
