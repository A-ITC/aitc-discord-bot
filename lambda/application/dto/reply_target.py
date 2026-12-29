"""Short-lived reply credentials, separate from durable execution identities."""

from __future__ import annotations
from typing import TYPE_CHECKING

from typing import TypedDict

if TYPE_CHECKING:
    from application.dto.command_execution_dto import ExecutionJob, ScheduledMessageBody


class ReplyTarget(TypedDict):
    id: str
    application_id: str
    token: str


def reply_target(job: ExecutionJob | ScheduledMessageBody) -> ReplyTarget:
    """実行データから返信に必要な情報を取り出す。"""
    return {
        "id": job["id"],
        "application_id": job["application_id"],
        "token": job["token"],
    }
