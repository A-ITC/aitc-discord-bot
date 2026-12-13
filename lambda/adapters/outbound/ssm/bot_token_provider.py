"""Read the encrypted Bot Token only when an operation needs authentication."""
import os


def bot_token(session):
    from botocore.config import Config
    parameter = session.client("ssm", config=Config(connect_timeout=1, read_timeout=2,
        retries={"total_max_attempts": 2})).get_parameter(
            Name=os.environ["BOT_TOKEN_PARAMETER_NAME"], WithDecryption=True)["Parameter"]
    if parameter.get("Type") != "SecureString" or not parameter.get("Value"):
        raise ValueError("Bot token must be SecureString")
    return parameter["Value"]
