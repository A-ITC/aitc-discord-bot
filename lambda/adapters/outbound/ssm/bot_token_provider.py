"""Read the encrypted Bot Token only when an operation needs authentication."""

from __future__ import annotations
from typing import TYPE_CHECKING

import os

from adapters.shared.discord.validation import bot_token as validate_bot_token

if TYPE_CHECKING:
    from boto3.session import Session


def bot_token(session: Session) -> str:
    """Botの認証Tokenを取得または検証する。"""
    from botocore.config import Config

    parameter = session.client(
        "ssm",
        config=Config(
            connect_timeout=1, read_timeout=2, retries={"total_max_attempts": 2}
        ),
    ).get_parameter(Name=os.environ["BOT_TOKEN_PARAMETER_NAME"], WithDecryption=True)[
        "Parameter"
    ]
    if parameter.get("Type") != "SecureString" or not parameter.get("Value"):
        raise ValueError("Bot token must be SecureString")
    return validate_bot_token(parameter["Value"])
