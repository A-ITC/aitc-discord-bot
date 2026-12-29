"""生成からSQS送信・受信変換までのメッセージ互換性を検証する。"""

import json
import os
import unittest
from unittest.mock import Mock, patch

from adapters.config import Config
from adapters.inbound.discord.command_input import prepare
from adapters.inbound.sqs.worker_input import worker_input
from adapters.outbound.sqs.job_queue import SqsJobQueue
from application.messages.command_message import CommandMessage
from application.messages.scheduled_message import ScheduledMessage
from tests.support.gatcha import APP, CHANNEL, DEST, NOW, SOURCE, interaction


class SqsJobQueueTests(unittest.TestCase):
    """メッセージ本文とキュー固有設定の責務分担を検証する。"""

    def test_scheduled_message_can_be_sent_and_decoded_without_reply_fields(self):
        """定時投稿の生成結果をSQS本文経由で実行入力へ渡せる。"""
        message = ScheduledMessage.create(
            guild_id=DEST,
            channel_id=CHANNEL,
            source_guild_id=SOURCE,
            scheduled_at=NOW,
            timer_version="v1",
        )
        client = Mock()
        with patch.dict(os.environ, GATCHA_QUEUE_URL="queue-url"):
            SqsJobQueue(lambda: client, delay=None).enqueue(message)
        client.send_message.assert_called_once()
        sent = client.send_message.call_args.kwargs
        self.assertEqual(sent["QueueUrl"], "queue-url")
        self.assertNotIn("DelaySeconds", sent)
        request = worker_input(json.loads(sent["MessageBody"]))
        self.assertEqual(request.job, message.to_mapping())
        self.assertIsNone(request.command)
        self.assertNotIn("token", request.job)

    def test_http_prepared_command_can_be_sent_and_decoded_with_the_same_contract(self):
        """HTTP受付とSQS受信が同じ通常コマンドの契約を使う。"""
        incoming = interaction(name="ping", roles=[])
        body = prepare(incoming, Config(APP, b"", frozenset({SOURCE})), now=NOW)
        message = CommandMessage.from_mapping(body)
        client = Mock()
        with patch.dict(os.environ, GATCHA_QUEUE_URL="queue-url"):
            SqsJobQueue(lambda: client).enqueue(message)
        client.send_message.assert_called_once()
        sent = client.send_message.call_args.kwargs
        self.assertEqual(sent["DelaySeconds"], 3)
        request = worker_input(json.loads(sent["MessageBody"]))
        self.assertEqual(request.job, body)
        self.assertEqual(request.command.name, "ping")
        self.assertEqual(request.action.command, "ping")
