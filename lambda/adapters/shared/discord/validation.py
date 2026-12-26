"""Protocol-specific identifier and token checks."""
import re
from application.messages.command_message import CommandMessage


def bot_token(value: object):
    """Botの認証Tokenを取得または検証する。"""
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,256}", value):
        raise ValueError("invalid_bot_token")
    return value


def interaction_token(value: object):
    """メッセージ共通の返信Token検証へ委譲する。"""
    return CommandMessage.validate_token(value)
