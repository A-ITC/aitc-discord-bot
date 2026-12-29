"""検証済みメッセージの投入契約。キューURL・配信遅延は実装側の設定。"""

from typing import Protocol

from application.messages.announcement_message import AnnouncementMessage
from application.messages.command_message import CommandMessage
from application.messages.scheduled_message import ScheduledMessage


class JobQueue(Protocol):
    """検証済みメッセージの投入先を表す。"""

    def enqueue(
        self, job: CommandMessage | ScheduledMessage | AnnouncementMessage
    ) -> None:
        """メッセージを送信先へ投入する。"""
        ...
