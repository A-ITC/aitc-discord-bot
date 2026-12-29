"""メッセージのJSON本文とキュー固有設定を使ってSQSへ送信する。"""

from __future__ import annotations
from typing import TYPE_CHECKING

import os

from application.messages.announcement_message import AnnouncementMessage
from application.messages.command_message import CommandMessage
from application.messages.scheduled_message import ScheduledMessage

if TYPE_CHECKING:
    from collections.abc import Callable
    from botocore.client import BaseClient


class SqsJobQueue:
    """検証済みメッセージを指定キューへ送信する。"""

    def __init__(
        self, client: Callable[[], BaseClient], *, delay: int | None = 3
    ) -> None:
        """SQSクライアントの取得処理と配信遅延を受け取る。"""
        self.client, self.delay = client, delay

    def enqueue(
        self, job: CommandMessage | ScheduledMessage | AnnouncementMessage
    ) -> None:
        """メッセージ自身が生成したJSON本文をSQSへ送信する。"""
        options = (
            {}
            if self.delay is None
            else {
                "DelaySeconds": self.delay,
            }
        )
        self.client().send_message(
            QueueUrl=os.environ["GATCHA_QUEUE_URL"],
            MessageBody=job.to_json(),
            **options,
        )
