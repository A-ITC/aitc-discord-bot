"""Lambda entry point for SQS gatcha delivery and management jobs."""
import json
import logging
import os

from discord_bot.gatcha import runtime
from discord_bot.gatcha.valueobjects.history_status import HistoryStatus

LOGGER = logging.getLogger("discord_bot.gatcha")
LOGGER.setLevel(logging.INFO)


def lambda_handler(event, context):
    from discord_bot.gatcha.service import Service
    from discord_bot.gatcha.transport import Discord, MemberLookup
    from botocore.config import Config

    source, api_id, region, profile = runtime.settings()
    repositories, _, session = runtime.aws()
    token = session.client("ssm", config=Config(connect_timeout=1, read_timeout=2, retries={"total_max_attempts": 2})).get_parameter(
        Name=os.environ["BOT_TOKEN_PARAMETER_NAME"], WithDecryption=True)["Parameter"]
    if token.get("Type") != "SecureString" or not token.get("Value"):
        raise ValueError("Bot token must be SecureString")
    service = Service(repositories, Discord(token["Value"]), MemberLookup(session, api_id, region), source,
                      set(os.environ["ALLOWED_GUILD_IDS"].split(",")), profile)
    failures = []
    for record in event["Records"]:
        try:
            if record.get("eventSource") != "aws:sqs":
                raise ValueError("Expected SQS event")
            job = json.loads(record["body"])
            service.process(job)
            state = repositories.history_for(job).find_by_job(job) or {}
            LOGGER.info("gatcha job=%s result=%s", job["id"], state.get("status", HistoryStatus.UNKNOWN))
        except Exception as error:
            # No bodies, tokens, HTTP paths or exception values in logs.
            LOGGER.error("gatcha record=%s exception_type=%s", record["messageId"], type(error).__name__)
            failures.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failures}
