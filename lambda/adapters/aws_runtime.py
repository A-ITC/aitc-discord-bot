"""Shared settings and lazy AWS wiring for gatcha intake and background Lambdas."""

from __future__ import annotations
from typing import TYPE_CHECKING

import os
from urllib.parse import urlsplit

from domain.value_objects.discord_id import DiscordId

if TYPE_CHECKING:
    from adapters.outbound.dynamodb import GatchaRepositories
    from adapters.outbound.dynamodb.member_mapping_repository import (
        MemberMappingRepository,
    )
    from application.messages.command_message import CommandMessage
    from application.messages.scheduled_message import ScheduledMessage
    from boto3.session import Session
    from botocore.client import BaseClient
    from composition import LazyDependency

_aws_clients = None
_member_mappings = None


def settings() -> tuple[str, str]:
    """登録元サーバーIDとWebプロフィールのベースURLを検証して返す。"""
    source = DiscordId(os.environ.get("GATCHA_SOURCE_GUILD_ID")).value
    profile = os.environ.get("WEB_PROFILE_BASE_URL", "")
    url = urlsplit(profile)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username
        or url.password
        or url.port not in (None, 443)
        or url.path not in ("", "/")
        or url.query
        or url.fragment
    ):
        raise ValueError("Invalid gatcha web configuration")
    return source, profile.rstrip("/")


def aws() -> tuple[GatchaRepositories, LazyDependency, Session]:
    """ガチャ用リポジトリ、遅延初期化するSQSクライアント、AWSセッションを返す。"""
    global _aws_clients
    if _aws_clients is None:
        import boto3
        from botocore.config import Config
        from adapters.outbound.dynamodb import GatchaRepositories

        sdk_config = Config(
            connect_timeout=1, read_timeout=2, retries={"total_max_attempts": 2}
        )
        session = boto3.Session()
        table = session.resource("dynamodb", config=sdk_config).Table(
            os.environ["GATCHA_TABLE_NAME"]
        )
        from composition import LazyDependency

        _aws_clients = (
            GatchaRepositories(table=table),
            LazyDependency(lambda: session.client("sqs", config=sdk_config)),
            session,
        )
    return _aws_clients


def member_mappings() -> MemberMappingRepository:
    """マスターテーブル用のメンバー対応リポジトリを取得する。"""
    global _member_mappings
    if _member_mappings is None:
        from botocore.config import Config
        from adapters.outbound.dynamodb.member_mapping_repository import (
            MemberMappingRepository,
        )

        _, _, session = aws()
        sdk_config = Config(
            connect_timeout=1, read_timeout=2, retries={"total_max_attempts": 2}
        )
        table = session.resource("dynamodb", config=sdk_config).Table(
            os.environ["MASTER_TABLE_NAME"]
        )
        _member_mappings = MemberMappingRepository(table=table)
    return _member_mappings


def enqueue(job: CommandMessage | ScheduledMessage, queue: BaseClient) -> None:
    """既存の投入窓口から共通のSQS送信アダプターへ委譲する。"""
    from adapters.outbound.sqs.job_queue import SqsJobQueue

    SqsJobQueue(lambda: queue).enqueue(job)
