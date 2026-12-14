"""Protocol-specific identifier and token checks."""
import re
from domain.errors import InvalidCommand


def bot_token(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,256}", value):
        raise ValueError("invalid_bot_token")
    return value


def interaction_token(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,256}", value):
        raise InvalidCommand("Interaction Tokenが不正です。")
    return value
