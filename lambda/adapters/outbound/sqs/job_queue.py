"""メッセージのJSON本文とキュー固有設定を使ってSQSへ送信する。"""
import os

from application.messages.command_message import CommandMessage
from application.messages.scheduled_message import ScheduledMessage


class SqsJobQueue:
    """検証済みメッセージを指定キューへ送信する。"""

    def __init__(self, client, *, delay=3):
        """SQSクライアントの取得処理と配信遅延を受け取る。"""
        self.client, self.delay = client, delay

    def enqueue(self, job: CommandMessage | ScheduledMessage):
        """メッセージ自身が生成したJSON本文をSQSへ送信する。"""
        options = {} if self.delay is None else {
            "DelaySeconds": self.delay,
        }
        self.client().send_message(QueueUrl=os.environ["GATCHA_QUEUE_URL"],
                                   MessageBody=job.to_json(), **options)
