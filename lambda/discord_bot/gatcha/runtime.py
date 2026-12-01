"""Shared settings and lazy AWS wiring for gatcha intake and background Lambdas."""
import json
import os
import re
import time
from urllib.parse import urlsplit

from .domain import command, snowflake
from .errors import InvalidCommand

_aws_clients = None


def settings():
    source = snowflake(os.environ.get("GATCHA_SOURCE_GUILD_ID"))
    api_id = os.environ.get("WEB_LOOKUP_API_ID", "")
    region = os.environ.get("WEB_LOOKUP_REGION", "")
    profile = os.environ.get("WEB_PROFILE_BASE_URL", "")
    url = urlsplit(profile)
    if (not re.fullmatch(r"[a-z0-9]+", api_id) or not re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-[0-9]+", region)
            or url.scheme != "https" or not url.hostname or url.username or url.password
            or url.port not in (None, 443) or url.path not in ("", "/") or url.query or url.fragment):
        raise ValueError("Invalid gatcha web configuration")
    return source, api_id, region, profile.rstrip("/")


def aws():
    global _aws_clients
    if _aws_clients is None:
        import boto3
        from botocore.config import Config
        from .repositories import GatchaRepositories
        sdk_config = Config(connect_timeout=1, read_timeout=2, retries={"total_max_attempts": 2})
        session = boto3.Session()
        table = session.resource("dynamodb", config=sdk_config).Table(os.environ["GATCHA_TABLE_NAME"])
        _aws_clients = (GatchaRepositories(table=table),
                        session.client("sqs", config=sdk_config), session)
    return _aws_clients


def accept(interaction, config):
    from ..responses import message
    try:
        source, *_ = settings()
        job = command(interaction, source, config.guild_ids, time.time())
        limit = interaction.get("attachment_size_limit", 10 * 1024 * 1024)
        if type(limit) is not int or limit <= 0:
            raise InvalidCommand("添付ファイルの上限値が不正です。")
        job["attachment_limit"] = limit
    except InvalidCommand as error:
        return message(str(error))
    _, queue, _ = aws()
    # Give Discord time to persist the initial deferred response before PATCHing it.
    queue.send_message(QueueUrl=os.environ["GATCHA_QUEUE_URL"], MessageBody=json.dumps(job), DelaySeconds=3)
    return {"type": 5, "data": {"flags": 0 if job["action"] == "draw" else 64}}
