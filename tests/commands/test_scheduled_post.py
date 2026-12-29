"""お知らせの定時実行・手動実行を本番の入口から検証する。"""

from datetime import UTC, datetime
from functools import partial
import json
import os
import time
from unittest.mock import patch

from adapters import aws_runtime
from adapters.inbound import command_scheduler_handler, command_worker_handler
from adapters.outbound.discord.transport import Discord
from composition import execution_service
from domain.errors import UnknownDelivery
from domain.services.announcement_text import announcement_text
from domain.services.management_authorization import ADMIN_ROLE_ID
from domain.value_objects.announcement_type import AnnouncementType
from domain.value_objects.discord_id import DISCORD_EPOCH_MS, TIMESTAMP_SHIFT
from tests.support.gatcha import CHANNEL, SENT, SOURCE, interaction
from tests.support.interactions import HandlerFixture, event_for
from tests.support.paths import ROOT

AUTO_CHANNEL = "333333333333333334"
JANUARY = datetime(2026, 12, 31, 15, tzinfo=UTC)
ANNIVERSARY = datetime(2027, 5, 8, 15, tzinfo=UTC)


class ScheduledPostTests(HandlerFixture):
    """Discordの外部通信だけを置き換え、投稿経路と履歴を確認する。"""

    def setUp(self) -> None:
        """投稿先・Bot通信・実行時刻のテスト環境を準備する。"""
        super().setUp()
        self.clock = time.time()
        self.enterContext(
            patch.dict(
                os.environ,
                AITC_GUILD_ID=SOURCE,
                ANNOUNCEMENT_CHANNEL_ID=AUTO_CHANNEL,
            )
        )
        self.enterContext(
            patch(
                "adapters.outbound.ssm.bot_token_provider.bot_token",
                return_value="bot-token",
            )
        )
        self.channel = self.enterContext(
            patch.object(
                Discord,
                "channel",
                return_value={
                    "guild_id": SOURCE,
                },
            )
        )
        self.post = self.enterContext(
            patch.object(
                Discord,
                "post",
                return_value={
                    "id": SENT,
                },
            )
        )
        self.reply = self.enterContext(patch.object(Discord, "reply", return_value={}))

    def _request(
        self, *, sequence: int = 0, roles: tuple[str, ...] = (ADMIN_ROLE_ID,)
    ) -> dict:
        """テスト用に一意のInteractionと型付き引数を生成する。"""
        option = {
            "type": 3,
            "name": "type",
            "value": "JAN",
        }
        request = interaction("scheduled_post", [option], roles=roles)
        timestamp = int(self.clock * 1000) - DISCORD_EPOCH_MS
        request["id"] = str((timestamp << TIMESTAMP_SHIFT) + sequence)
        return event_for(request)

    def _enqueue(self, stamp: datetime, schedule: str, now: float) -> dict:
        """予定イベントを定時起動Lambdaに渡す。"""
        with patch.object(command_scheduler_handler.time, "time", return_value=now):
            return command_scheduler_handler.lambda_handler(
                {
                    "scheduled_time": stamp.isoformat(),
                    "announcement": schedule,
                },
                None,
            )

    def _work(self, body: str, now: float) -> dict:
        """定時ジョブをワーカーへ渡し、部分失敗応答を取得する。"""
        with patch(
            "composition.execution_service",
            partial(execution_service, clock=lambda: now),
        ):
            return command_worker_handler.lambda_handler(
                {
                    "Records": [
                        {
                            "messageId": "announcement-message",
                            "eventSource": "aws:sqs",
                            "body": body,
                        }
                    ],
                },
                None,
            )

    def _queued_body(self) -> str:
        """定時起動Lambdaが実際に送信したSQS本文を取り出す。"""
        queue = aws_runtime.aws.return_value[1]
        return queue.send_message.call_args.kwargs["MessageBody"]

    def test_manual_execution_posts_to_invoking_channel_and_privately_links(
        self,
    ) -> None:
        """同一Interactionでは一度だけ投稿し、別の実行では再び投稿する。"""
        request = self._request()
        for event in (request, request, self._request(sequence=1)):
            acknowledgement = self.invoke(event, 202)
            self.assertEqual(acknowledgement["data"]["flags"], 64)
        self.assertEqual(self.post.call_count, 2)
        self.assertTrue(
            all(
                call.args[0]["channel_id"] == CHANNEL
                for call in self.post.call_args_list
            )
        )
        self.assertEqual(self.reply.call_count, 2)
        self.assertIn(
            f"https://discord.com/channels/{SOURCE}/{CHANNEL}/{SENT}",
            self.reply.call_args.args[1]["content"],
        )
        records = self.table.query_items(f"ANNOUNCEMENT_HISTORY|{SOURCE}|monthly")
        self.assertEqual(len(records), 2)
        self.assertTrue(
            all(
                row["status"] == "SUCCESS"
                and row["channel_id"] == CHANNEL
                and row["posted_message_id"] == SENT
                and row["mode"] == "MANUAL"
                for row in records
            )
        )

    def test_manual_no_announcement_channel_and_role_required(self) -> None:
        """設定が空でも指定管理者は実行でき、権限がないと本人に案内する。"""
        with patch.dict(os.environ, ANNOUNCEMENT_CHANNEL_ID=""):
            rejected = self.invoke(self._request(roles=()), 202)
            self.assertEqual(rejected["data"]["flags"], 64)
            self.assertIn("指定管理者ロール", self.reply.call_args.args[1]["content"])
            self.post.assert_not_called()
            self.invoke(self._request(sequence=1), 202)
        self.post.assert_called_once()

    def test_scheduler_and_worker_use_jst_type_and_deduplicate_replays(self) -> None:
        """手動投稿後も月替わり・周年が指定チャンネルに一度ずつ投稿される。"""
        self.invoke(self._request(), 202)
        for stamp, schedule, kind, expected_date_text in (
            (JANUARY, "monthly", "JAN", "2027年"),
            (ANNIVERSARY, "anniversary", "ANNUAL", "AITCサーバー6周年"),
        ):
            with self.subTest(schedule=schedule):
                now = stamp.timestamp() + 1
                self.assertEqual(self._enqueue(stamp, schedule, now)["queued"], 1)
                body = self._queued_body()
                self.assertEqual(json.loads(body)["type"], kind)
                for _ in range(2):
                    self.assertEqual(self._work(body, now)["batchItemFailures"], [])
                self.assertEqual(
                    self.post.call_args.args[0]["channel_id"], AUTO_CHANNEL
                )
                self.assertIn(
                    expected_date_text, self.post.call_args.args[1]["content"]
                )
                history = self.table.query_items(
                    f"ANNOUNCEMENT_HISTORY|{SOURCE}|{schedule}"
                )
                automatic = [row for row in history if row["mode"] == "AUTO"]
                self.assertEqual(len(automatic), 1)
                self.assertEqual(automatic[0]["status"], "SUCCESS")
        self.assertEqual(self.post.call_count, 3)
        self.reply.assert_called_once()

    def test_auto_disabled_expired_or_wrong_guild_does_not_post(self) -> None:
        """定時設定・時刻・Botが確認した所属サーバーをすべて照合する。"""
        scheduled_at = JANUARY.timestamp()
        with patch.dict(os.environ, ANNOUNCEMENT_CHANNEL_ID=""):
            self.assertEqual(
                self._enqueue(JANUARY, "monthly", scheduled_at)["queued"], 0
            )
        self.assertEqual(
            self._enqueue(JANUARY, "monthly", scheduled_at + 301)["queued"], 0
        )
        self.assertEqual(self._enqueue(JANUARY, "monthly", scheduled_at)["queued"], 1)
        body = self._queued_body()
        self._work(body, scheduled_at + 301)
        self.channel.assert_not_called()
        self.assertEqual(
            self.table.query_items(f"ANNOUNCEMENT_HISTORY|{SOURCE}|monthly")[0][
                "status"
            ],
            "EXPIRED",
        )
        self.channel.return_value = {
            "guild_id": "222222222222222223",
        }
        self._enqueue(ANNIVERSARY, "anniversary", ANNIVERSARY.timestamp())
        with self.assertLogs(level="INFO"):
            self._work(self._queued_body(), ANNIVERSARY.timestamp())
        self.assertEqual(
            self.table.query_items(f"ANNOUNCEMENT_HISTORY|{SOURCE}|anniversary")[0][
                "status"
            ],
            "FAILED",
        )
        self.post.assert_not_called()

    def test_unknown_manual_delivery_is_reported_and_never_reposted(self) -> None:
        """Discordへの送信が成否不明の場合、履歴と本人向け案内で確認できる。"""
        self.post.side_effect = UnknownDelivery("write timeout")
        request = self._request()
        with self.assertLogs(level="ERROR"):
            self.invoke(request, 202)
            self.invoke(request, 202)
        self.post.assert_called_once()
        self.reply.assert_called_once()
        self.assertIn(
            "投稿結果を確認できません", self.reply.call_args.args[1]["content"]
        )
        records = self.table.query_items(f"ANNOUNCEMENT_HISTORY|{SOURCE}|monthly")
        self.assertEqual(records[0]["status"], "UNKNOWN")
        self.assertNotIn("posted_message_id", records[0])

    def test_unknown_automatic_delivery_is_recorded_and_never_reposted(self) -> None:
        """送信結果が不明な定時投稿をSQSが再配信しても再送しない。"""
        now = JANUARY.timestamp()
        self._enqueue(JANUARY, "monthly", now)
        body = self._queued_body()
        self.post.side_effect = UnknownDelivery("write timeout")
        with self.assertLogs(level="ERROR"):
            self._work(body, now)
            self._work(body, now + 90)
        self.post.assert_called_once()
        self.reply.assert_not_called()
        records = self.table.query_items(f"ANNOUNCEMENT_HISTORY|{SOURCE}|monthly")
        self.assertEqual(records[0]["status"], "UNKNOWN")

    def test_discord_choices_match_all_announcement_text_types(self) -> None:
        """登録する13択と全種類の本文が対応することを確認する。"""
        path = ROOT / "commands" / "scheduled_post.json"
        option = json.loads(path.read_text(encoding="utf-8"))["options"][0]
        self.assertTrue(option["required"])
        self.assertEqual(
            [choice["value"] for choice in option["choices"]],
            [post_type.value for post_type in AnnouncementType],
        )
        self.assertEqual(
            len({announcement_text(kind, 2027) for kind in AnnouncementType}), 13
        )
