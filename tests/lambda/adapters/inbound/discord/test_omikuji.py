"""おみくじの二つの入口からDiscord返信までを検証する。"""

import time
import unittest
from unittest.mock import Mock, patch

from adapters import aws_runtime as runtime
from adapters.config import Config
from adapters.inbound.discord.interactions import dispatch
from adapters.inbound.http.responses import RequestError
from adapters.outbound.dynamodb import GatchaRepositories
from composition import interaction_dependencies
from domain.services.omikuji_rules import draw
from domain.value_objects.discord_id import DISCORD_EPOCH_MS, TIMESTAMP_SHIFT
from tests.support.fake_dynamodb import MemoryTable
from tests.support.gatcha import APP, AUTHOR, SOURCE, interaction
from tests.support.gatcha_components_v2 import decode_request


class OmikujiInteractionTests(unittest.TestCase):
    """実データベースやDiscordを使わず、おみくじの公開返信を確認する。"""

    def setUp(self) -> None:
        """履歴をメモリに保存し、Discordへの通信を記録する。"""
        self.table = MemoryTable()
        self.queue = Mock()
        repositories = GatchaRepositories(table=self.table)
        self.enterContext(
            patch.object(runtime, "aws", return_value=(repositories, self.queue, None))
        )
        self.enterContext(patch.dict("os.environ", ALLOWED_GUILD_IDS=SOURCE))
        self.network = self.enterContext(
            patch("adapters.outbound.discord.transport.request")
        )
        self.config = Config(APP, b"0" * 32, frozenset({SOURCE}))

    def test_slash_and_another_members_redraw_create_separate_public_replies(
        self,
    ) -> None:
        """押下時の返信先を使い、再試行と同じ操作の再送で再抽選しない。"""
        slash_time_ms = time.time_ns() // 1_000_000 - 10_000
        button_time_ms = slash_time_ms + 2_000
        slash_id = (slash_time_ms - DISCORD_EPOCH_MS) << TIMESTAMP_SHIFT
        button_id = (button_time_ms - DISCORD_EPOCH_MS) << TIMESTAMP_SHIFT
        slash = interaction(name="omikuji")
        slash.update(id=str(slash_id), token="slash-token")
        slash["member"]["user"] = {
            "id": AUTHOR,
            "username": "slash.user",
        }
        button = self._button()
        button.update(id=str(button_id), token="button-token")
        button["member"]["user"] = {
            "id": "555555555555555556",
            "username": "button.user",
        }
        button["message"] = {
            "id": "888888888888888888",
            "interaction_metadata": {
                "id": slash["id"],
                "user": slash["member"]["user"],
            },
        }
        self.network.side_effect = [
            (204, b""),
            (200, b"{}"),
            (204, b""),
            (429, b'{"retry_after":0}'),
            (200, b"{}"),
            (400, b'{"code":40060}'),
        ]

        with (
            patch("domain.strategies.omikuji_strategy.draw", wraps=draw) as draw_result,
            self.assertLogs(level="WARNING"),
        ):
            for request in (slash, button, button):
                self.assertIsNone(
                    dispatch(request, self.config, interaction_dependencies())
                )
        self.assertEqual(draw_result.call_count, 2)
        self.queue.send_message.assert_not_called()

        calls = self.network.call_args_list
        slash_callback = f"/api/v10/interactions/{slash['id']}/slash-token/callback"
        button_callback = f"/api/v10/interactions/{button['id']}/button-token/callback"
        slash_reply = f"/api/v10/webhooks/{APP}/slash-token/messages/@original"
        button_reply = f"/api/v10/webhooks/{APP}/button-token/messages/@original"
        self.assertEqual(
            [request.args[1:3] for request in calls],
            [
                ("POST", slash_callback),
                ("PATCH", slash_reply),
                ("POST", button_callback),
                ("PATCH", button_reply),
                ("PATCH", button_reply),
                ("POST", button_callback),
            ],
        )
        for index in (0, 2, 5):
            callback, _ = decode_request(*calls[index].args[3:5])
            self.assertEqual(
                callback,
                {
                    "type": 5,
                },
            )
        first_card, first_files = decode_request(*calls[3].args[3:5])
        retried_card, retried_files = decode_request(*calls[4].args[3:5])
        slash_card, _ = decode_request(*calls[1].args[3:5])
        for card, actor, timestamp_ms in (
            (slash_card, slash["member"], slash_time_ms),
            (first_card, button["member"], button_time_ms),
        ):
            user = actor["user"]
            header, _, _, date, row = card["components"][0]["components"]
            name = user["username"].replace(".", r"\.")
            lines = header["components"][1]["content"].splitlines()
            self.assertEqual(lines[0], f"{name}さん (<@{user['id']}>)")
            self.assertTrue(lines[1].startswith("あなたの今日の運勢は..."))
            self.assertEqual(card["allowed_mentions"]["parse"], [])
            self.assertEqual(date["content"], f"<t:{timestamp_ms // 1000}:d>")
            self.assertEqual(row["components"][0]["label"], "おみくじを引く")
        self.assertEqual(retried_card, first_card)
        self.assertEqual(retried_card["flags"], 32768)
        self.assertEqual(len(first_files), 1)
        self.assertEqual(len(retried_files), 1)
        self.assertEqual(
            first_files[0].get_payload(decode=True),
            retried_files[0].get_payload(decode=True),
        )
        self.assertEqual(
            {
                record["job_id"]: record["status"]
                for record in self.table.items.values()
            },
            {
                slash["id"]: "SUCCESS",
                button["id"]: "SUCCESS",
            },
        )

    def test_components_with_another_id_or_type_are_rejected(self) -> None:
        """おみくじのボタンと一致しない操作を受け付けない。"""
        for custom_id, component_type in (
            ("omikuji:redraw-other", 2),
            ("omikuji:redraw", 3),
            ("omikuji:redraw", 2.0),
        ):
            request = self._button()
            request["data"].update(custom_id=custom_id, component_type=component_type)
            with (
                self.subTest(custom_id=custom_id, component_type=component_type),
                self.assertRaises(RequestError) as caught,
            ):
                dispatch(request, self.config, interaction_dependencies())
            self.assertEqual(caught.exception.reason, "unsupported_interaction")
        self.network.assert_not_called()
        self.assertEqual(self.table.items, {})

    @staticmethod
    def _button() -> dict:
        """おみくじボタンのクリック入力を作る。"""
        request = interaction(name="omikuji")
        request["type"] = 3
        request["data"] = {
            "custom_id": "omikuji:redraw",
            "component_type": 2,
        }
        return request
