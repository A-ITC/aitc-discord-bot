"""署名付きmailコマンドとモーダル受付を検証する。"""

import copy
from unittest.mock import Mock, patch

from adapters.inbound.discord.dependencies import (
    IntakeDependencies,
    InteractionDependencies,
)
from adapters.inbound.discord.mail import modal
from domain.errors import InvalidCommand
from tests.support.interactions import COMMAND, GUILD_ID, HandlerFixture, event_for

USER = "555555555555555555"


class MailIntakeTests(HandlerFixture):
    """HTTP境界から本人限定応答と入力検証を確認する。"""

    def setUp(self):
        """既存の署名付きHTTPテストにmail依存を追加する。"""
        super().setUp()
        self.service = Mock()
        self.service.send.return_value = "AITCへ問い合わせを送信しました。"
        self.command_service = Mock()
        self.command_service.open_modal.side_effect = modal
        self.responder = Mock()
        self.responder.acknowledge.return_value = True
        self.callback = self.responder.acknowledge
        self.dependencies = InteractionDependencies(
            IntakeDependencies(Mock(), Mock(), Mock(), self.responder),
            mail_command=lambda: self.command_service,
            send_mail=lambda: self.service,
        )
        dependency = patch(
            "adapters.inbound.command_intake_handler.interaction_dependencies",
            return_value=self.dependencies,
        )
        dependency.start()
        self.addCleanup(dependency.stop)
        self.request = copy.deepcopy(COMMAND)
        self.request["member"] = {
            "user": {
                "id": USER,
                "username": "sender",
            },
            "roles": [],
        }
        self.request["data"] = {
            "type": 1,
            "name": "mail",
            "options": [
                {
                    "type": 1,
                    "name": "send",
                }
            ],
        }

    def submission(self):
        """表示されたモーダルと同じ識別子の送信イベントを作る。"""
        request = copy.deepcopy(self.request)
        request["type"] = 5
        request["data"] = {
            "custom_id": modal(USER, GUILD_ID, request["channel_id"])["data"][
                "custom_id"
            ],
            "components": [
                {
                    "type": 18,
                    "component": {
                        "type": 3,
                        "custom_id": "category",
                        "values": ["OTHER"],
                    },
                },
                {
                    "type": 18,
                    "component": {
                        "type": 4,
                        "custom_id": "body",
                        "value": "問い合わせ本文",
                    },
                },
            ],
        }
        return request

    def test_modal_is_returned_before_acknowledgement(self):
        """仮応答を送らず指定構造のモーダルを開く。"""
        result = self.invoke(event_for(self.request), 200)
        self.assertEqual(result["type"], 9)
        self.assertEqual(result["data"]["title"], "AITCへの問い合わせ")
        self.assertLessEqual(len(result["data"]["custom_id"]), 100)
        self.assertEqual(
            [value["type"] for value in result["data"]["components"]], [18, 18]
        )
        self.responder.acknowledge.assert_not_called()
        self.command_service.open_modal.assert_called_once_with(
            USER, GUILD_ID, self.request["channel_id"]
        )
        self.service.send.assert_not_called()

    def test_missing_configuration_is_private(self):
        """未設定ならモーダルを開かず本人へ案内する。"""
        self.command_service.open_modal.side_effect = InvalidCommand("未設定です")
        result = self.invoke(event_for(self.request), 200)
        self.assertEqual(result["type"], 4)
        self.assertEqual(result["data"]["flags"], 64)

    def test_submission_is_private_and_uses_current_actor(self):
        """送信者情報を変換し、仮応答と最終返信を本人限定で行う。"""
        self.invoke(event_for(self.submission()), 202)
        self.assertEqual(
            self.responder.acknowledge.call_args.args[1]["data"]["flags"], 64
        )
        inquiry = self.service.send.call_args.args[0]
        self.assertEqual(self.command_service.mock_calls, [])
        self.assertEqual((inquiry.body, inquiry.user_id), ("問い合わせ本文", USER))
        self.assertEqual(
            self.responder.reply.call_args.args[1]["allowed_mentions"],
            {
                "parse": [],
            },
        )

    def test_other_actor_or_invalid_components_are_rejected(self):
        """別ユーザー・別実行元・不正カテゴリ・重複部品を拒否する。"""
        valid = self.submission()
        cases = []
        other_user = copy.deepcopy(valid)
        other_user["member"]["user"]["id"] = "666666666666666666"
        cases.append(other_user)
        other_channel = copy.deepcopy(valid)
        other_channel["channel_id"] = "666666666666666666"
        cases.append(other_channel)
        invalid_category = copy.deepcopy(valid)
        invalid_category["data"]["components"][0]["component"]["values"] = [
            "OTHER",
            "MEMBER",
        ]
        cases.append(invalid_category)
        duplicate = copy.deepcopy(valid)
        duplicate["data"]["components"][1] = duplicate["data"]["components"][0]
        cases.append(duplicate)
        blank = copy.deepcopy(valid)
        blank["data"]["components"][1]["component"]["value"] = " \n"
        cases.append(blank)
        for request in cases:
            with self.subTest(data=request["data"]):
                result = self.invoke(event_for(request), 200)
                self.assertEqual(result["data"]["flags"], 64)
        self.service.send.assert_not_called()

    def test_invalid_signature_or_dm_is_rejected(self):
        """既存の署名検証とサーバー限定の境界を維持する。"""
        event = event_for(self.submission())
        event["headers"]["x-signature-ed25519"] = "00" * 64
        self.invoke(event, 401)
        request = self.submission()
        request.pop("guild_id")
        self.invoke(event_for(request), 403)
        self.service.send.assert_not_called()

    def test_duplicate_callback_does_not_execute(self):
        """初回応答済みのイベントは再実行しない。"""
        self.responder.acknowledge.return_value = False
        self.invoke(event_for(self.submission()), 202)
        self.service.send.assert_not_called()

    def test_config_is_private_and_receives_destination_ids(self):
        """設定コマンドの引数と権限情報を渡し、本人限定で応答する。"""
        from domain.services.management_authorization import ADMIN_ROLE_ID
        from domain.value_objects.mail import MailDestination

        self.request["member"]["roles"] = [ADMIN_ROLE_ID]
        self.request["data"]["options"] = [
            {
                "type": 1,
                "name": "config",
                "options": [
                    {
                        "type": 3,
                        "name": "guild",
                        "value": GUILD_ID,
                    },
                    {
                        "type": 3,
                        "name": "channel",
                        "value": self.request["channel_id"],
                    },
                ],
            }
        ]
        self.command_service.configure.return_value = "問い合わせ先を設定しました。"
        self.invoke(event_for(self.request), 202)
        self.command_service.configure.assert_called_once_with(
            GUILD_ID,
            [ADMIN_ROLE_ID],
            MailDestination(GUILD_ID, self.request["channel_id"]),
            self.request["id"],
        )
        self.assertEqual(self.callback.call_args.args[1]["data"]["flags"], 64)

    def test_real_composition_sends_once_without_persisting_body(self):
        """実際の依存組み立てとRepositoryを通して投稿の重複を防ぐ。"""
        import os
        from composition import interaction_dependencies
        from domain.value_objects.mail import MailDestination
        from tests.support.interactions import interactions

        self.repositories.mail.configure(
            MailDestination(GUILD_ID, self.request["channel_id"]), "111111111111111111"
        )
        with (
            patch.dict(os.environ, GATCHA_SOURCE_GUILD_ID=GUILD_ID),
            patch(
                "adapters.outbound.discord.mail_gateway.DiscordMailGateway"
            ) as gateway,
            patch.object(
                interactions,
                "interaction_dependencies",
                side_effect=interaction_dependencies,
            ),
        ):
            gateway.return_value.send.return_value = "777777777777777777"
            for _ in range(2):
                result = interactions.lambda_handler(event_for(self.submission()), None)
                self.assertEqual(result["statusCode"], 202)
            gateway.return_value.send.assert_called_once()
        history = self.table.get("MAIL_HISTORY", self.request["id"])
        self.assertEqual(history["status"], "SUCCESS")
        self.assertNotIn("問い合わせ本文", str(self.table.items))

    def test_invalid_configuration_still_uses_private_deferred_reply(self):
        """設定引数やロールの不備を仮応答後に通知し、設定を変更しない。"""
        cases = []
        missing = copy.deepcopy(self.request)
        missing["data"]["options"][0]["name"] = "config"
        cases.append((missing, "送信先のguildとchannelを指定してください。"))
        for roles, guild, expected in [
            (None, GUILD_ID, "管理者ロールを確認できませんでした。"),
            ([], "invalid", "IDは文字列のDiscord IDを指定してください。"),
        ]:
            request = copy.deepcopy(missing)
            request["member"]["roles"] = roles
            request["data"]["options"][0]["options"] = [
                {
                    "type": 3,
                    "name": "guild",
                    "value": guild,
                },
                {
                    "type": 3,
                    "name": "channel",
                    "value": request["channel_id"],
                },
            ]
            cases.append((request, expected))
        for request, expected in cases:
            with self.subTest(expected=expected):
                self.invoke(event_for(request), 202)
                self.assertEqual(self.callback.call_args.args[1]["data"]["flags"], 64)
                self.assertEqual(
                    self.responder.reply.call_args.args[1]["content"], expected
                )
        self.command_service.configure.assert_not_called()

    def test_real_composition_opens_modal_without_bot_dependencies(self):
        """モーダル表示では送信用のBot通信やToken取得を初期化しない。"""
        from composition import interaction_dependencies
        from domain.value_objects.mail import MailDestination
        from tests.support.interactions import interactions

        self.repositories.mail.configure(
            MailDestination(GUILD_ID, self.request["channel_id"]), "111111111111111111"
        )
        with (
            patch(
                "adapters.outbound.discord.mail_gateway.DiscordMailGateway"
            ) as gateway,
            patch("adapters.outbound.ssm.bot_token_provider.bot_token") as token,
            patch.object(
                interactions,
                "interaction_dependencies",
                side_effect=interaction_dependencies,
            ),
        ):
            result = self.invoke(event_for(self.request), 200)
        self.assertEqual(result["type"], 9)
        gateway.assert_not_called()
        token.assert_not_called()
        self.assertIsNone(self.table.get("MAIL_HISTORY", self.request["id"]))
