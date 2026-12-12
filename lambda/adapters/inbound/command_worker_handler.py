"""SQS entry point for commands, legacy gatcha jobs and scheduled posts."""
import json
import logging
import os

from adapters import aws_runtime as runtime
from adapters.inbound.sqs.worker_input import worker_input

LOGGER = logging.getLogger("discord_bot.gatcha")
LOGGER.setLevel(logging.INFO)


def lambda_handler(event, context):
    from composition import worker_service

    repositories, _, session = runtime.aws()
    service = worker_service(repositories, session, set(os.environ["ALLOWED_GUILD_IDS"].split(",")),
                      remaining_millis=getattr(context, "get_remaining_time_in_millis", None))
    failures = []
    for record in event["Records"]:
        try:
            if record.get("eventSource") != "aws:sqs":
                raise ValueError("Expected SQS event")
            from adapters.inbound.discord.interactions import _unique_object, _reject_constant
            job = json.loads(record["body"], object_pairs_hook=_unique_object, parse_constant=_reject_constant)
            service.execute(worker_input(job))
            LOGGER.info("command record=%s result=processed", record["messageId"])
        except Exception as error:
            # No bodies, tokens, HTTP paths or exception values in logs.
            LOGGER.error("gatcha record=%s exception_type=%s", record["messageId"], type(error).__name__)
            failures.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failures}
