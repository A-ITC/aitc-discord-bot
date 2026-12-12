"""Protocol-specific identifier and token checks."""
import re
from domain.errors import InvalidCommand
from domain.services.gatcha_rules import snowflake

def interaction_token(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,256}", value):
        raise InvalidCommand("Interaction Tokenが不正です。")
    return value
