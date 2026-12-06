"""Lambda entry point for SQS gatcha delivery and management jobs."""
import json
import logging
import os

from discord_bot.gatcha import runtime
from discord_bot.gatcha.valueobjects.history_status import HistoryStatus
from discord_bot.gatcha.jobs import HistoryIdentity

LOGGER = logging.getLogger("discord_bot.gatcha")
LOGGER.setLevel(logging.INFO)


def lambda_handler(event, context):
    from discord_bot.bootstrap import build_service
    from discord_bot.gatcha.transport import Discord
    from botocore.config import Config

    source, profile = runtime.settings()
    repositories, _, session = runtime.aws()
    token = session.client("ssm", config=Config(connect_timeout=1, read_timeout=2, retries={"total_max_attempts": 2})).get_parameter(
        Name=os.environ["BOT_TOKEN_PARAMETER_NAME"], WithDecryption=True)["Parameter"]
    if token.get("Type") != "SecureString" or not token.get("Value"):
        raise ValueError("Bot token must be SecureString")
    service = build_service(repositories, Discord(token["Value"]), runtime.member_mappings(), source,
                      set(os.environ["ALLOWED_GUILD_IDS"].split(",")), profile,
                      remaining_millis=getattr(context, "get_remaining_time_in_millis", None))
    failures = []
    for record in event["Records"]:
        try:
            if record.get("eventSource") != "aws:sqs":
                raise ValueError("Expected SQS event")
            job = json.loads(record["body"])
            service.process(job)
            identity = HistoryIdentity.from_job(job)
            state = repositories.history_for(identity).find_by_job(identity)
            LOGGER.info("gatcha job=%s result=%s", job["id"], state.status if state is not None else HistoryStatus.UNKNOWN)
        except Exception as error:
            # No bodies, tokens, HTTP paths or exception values in logs.
            LOGGER.error("gatcha record=%s exception_type=%s", record["messageId"], type(error).__name__)
            failures.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failures}
