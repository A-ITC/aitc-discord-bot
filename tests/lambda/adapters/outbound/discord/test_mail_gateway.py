"""問い合わせ先の権限と投稿内容を検証する。"""

import unittest
from unittest.mock import Mock

from adapters.outbound.discord.errors import DiscordError
from adapters.outbound.discord.mail_gateway import (
    DiscordMailGateway,
    REQUIRED_PERMISSIONS,
    can_post,
)
from adapters.outbound.discord.transport import Discord
from domain.errors import (
    ExternalOperationRejected,
    InvalidCommand,
    RejectionReason,
    UnknownDelivery,
)
from domain.value_objects.mail import Inquiry, MailCategory, MailDestination

GUILD = "222222222222222222"
CHANNEL = "333333333333333333"
BOT = "111111111111111111"


class MailGatewayTests(unittest.TestCase):
    """ロール上書きと一度の投稿を確認する。"""

    def setUp(self):
        """サーバー・ロール・Botの応答を用意する。"""
        self.guild = {
            "id": GUILD,
            "name": "送信元サーバー",
            "roles": [
                {
                    "id": GUILD,
                    "permissions": str(REQUIRED_PERMISSIONS),
                }
            ],
        }
        self.member = {
            "roles": [],
        }
        self.channel = {
            "id": CHANNEL,
            "guild_id": GUILD,
            "type": 0,
            "name": "問い合わせ先",
            "permission_overwrites": [],
        }
        self.client = Mock(spec=Discord)
        self.client.guild.return_value = self.guild
        self.client.channel.return_value = self.channel
        self.client.current_user.return_value = {
            "id": BOT,
        }
        self.client.guild_member.return_value = self.member
        self.gateway = DiscordMailGateway(self.client)
        self.destination = MailDestination(GUILD, CHANNEL)

    def test_required_permissions_and_channel_type(self):
        """通常テキスト以外や必要な権限の欠落を拒否する。"""
        self.gateway.validate(self.destination)
        self.client.channel.assert_called_once_with(CHANNEL)
        self.client.guild.assert_called_once_with(GUILD)
        self.client.current_user.assert_called_once_with()
        self.client.guild_member.assert_called_once_with(GUILD, BOT)
        for channel_type in [5, 10, 11, 12, 15, 2]:
            self.channel["type"] = channel_type
            with (
                self.subTest(channel_type=channel_type),
                self.assertRaises(InvalidCommand),
            ):
                self.gateway.validate(self.destination)
        self.channel["type"] = 0
        for missing in [1 << 10, 1 << 11, 1 << 14]:
            self.guild["roles"][0]["permissions"] = str(REQUIRED_PERMISSIONS & ~missing)
            with self.subTest(missing=missing), self.assertRaises(InvalidCommand):
                self.gateway.validate(self.destination)

    def test_member_fetch_rejection_prevents_permission_validation(self):
        """Botのメンバー情報が取得できない場合は業務例外へ変換する。"""
        for status, code, reason in (
            (403, 50001, RejectionReason.ACCESS_DENIED),
            (404, 10007, RejectionReason.NOT_FOUND),
        ):
            self.client.guild_member.side_effect = DiscordError(status, code)
            with (
                self.subTest(status=status),
                self.assertRaises(ExternalOperationRejected) as raised,
            ):
                self.gateway.validate(self.destination)
            self.assertEqual(raised.exception.reason, reason)

    def test_role_union_member_override_and_administrator(self):
        """ロールの許可を和集合にし、個人上書きを最後に適用する。"""
        self.member["roles"] = ["role-a", "role-b"]
        self.channel["permission_overwrites"] = [
            {
                "type": 0,
                "id": "role-a",
                "deny": str(1 << 11),
                "allow": "0",
            },
            {
                "type": 0,
                "id": "role-b",
                "deny": "0",
                "allow": str(1 << 11),
            },
        ]
        self.assertTrue(can_post(self.guild, self.member, self.channel, BOT))
        self.channel["permission_overwrites"].append(
            {
                "type": 1,
                "id": BOT,
                "deny": str(1 << 11),
                "allow": "0",
            }
        )
        self.assertFalse(can_post(self.guild, self.member, self.channel, BOT))
        self.guild["roles"][0]["permissions"] = "8"
        self.assertTrue(can_post(self.guild, self.member, self.channel, BOT))

    def test_one_embed_contains_body_and_context_without_mentions(self):
        """上限の本文と送信者情報を一度の投稿へまとめる。"""
        inquiry = Inquiry(
            "444444444444444444",
            "555555555555555555",
            "送信者",
            GUILD,
            CHANNEL,
            123456,
            MailCategory.OTHER,
            "あ" * 4000,
        )
        self.client.post.return_value = {
            "id": "777777777777777777",
        }
        self.assertEqual(
            self.gateway.send(inquiry, self.destination), "777777777777777777"
        )
        self.client.post.assert_called_once()
        payload = self.client.post.call_args.args[1]
        self.assertEqual(payload["allowed_mentions"]["parse"], [])
        self.assertEqual(payload["embeds"][0]["description"], inquiry.body)
        self.assertIn("送信者", str(payload["embeds"][0]["fields"]))
        self.client.post.return_value = {}
        with self.assertRaises(UnknownDelivery):
            self.gateway.send(inquiry, self.destination)
