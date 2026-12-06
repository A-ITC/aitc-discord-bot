"""Shared settings and lazy AWS wiring for gatcha intake and background Lambdas."""
import json
import os
import time
from urllib.parse import urlsplit

from .domain import snowflake
from .command_parser import command
from .errors import InvalidCommand

_aws_clients = None
_member_mappings = None


def settings():
    source = snowflake(os.environ.get("GATCHA_SOURCE_GUILD_ID"))
    profile = os.environ.get("WEB_PROFILE_BASE_URL", "")
    url = urlsplit(profile)
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or url.port not in (None, 443) or url.path not in ("", "/") or url.query or url.fragment):
        raise ValueError("Invalid gatcha web configuration")
    return source, profile.rstrip("/")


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


def member_mappings():
    global _member_mappings
    if _member_mappings is None:
        from botocore.config import Config
        from .repositories.member_mapping_repository import MemberMappingRepository
        _, _, session = aws()
        sdk_config = Config(connect_timeout=1, read_timeout=2, retries={"total_max_attempts": 2})
        table = session.resource("dynamodb", config=sdk_config).Table(os.environ["MASTER_TABLE_NAME"])
        _member_mappings = MemberMappingRepository(table=table)
    return _member_mappings


def prepare(interaction, config):
    source, *_ = settings()
    job = command(interaction, source, config.guild_ids, time.time())
    limit = interaction.get("attachment_size_limit", 10 * 1024 * 1024)
    if type(limit) is not int or limit <= 0:
        raise InvalidCommand("添付ファイルの上限値が不正です。")
    job["attachment_limit"] = limit
    return job


def enqueue(job, queue):
    # Keep the existing delay for workers and ambiguous send-result notifications.
    queue.send_message(QueueUrl=os.environ["GATCHA_QUEUE_URL"], MessageBody=json.dumps(job), DelaySeconds=3)
