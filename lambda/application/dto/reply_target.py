"""Short-lived reply credentials, separate from durable execution identities."""
from typing import TypedDict


class ReplyTarget(TypedDict):
    id: str
    application_id: str
    token: str


def reply_target(job) -> ReplyTarget:
    return {
        "id": job["id"],
        "application_id": job["application_id"],
        "token": job["token"],
    }
