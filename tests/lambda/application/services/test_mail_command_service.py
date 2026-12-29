"""mailコマンドの共通窓口確認と設定を検証する。"""

import unittest
from unittest.mock import Mock

from adapters.outbound.dynamodb.mail_repository import MailRepository
from application.services.mail_command_service import MailCommandService
from domain.errors import InvalidCommand
from domain.services.management_authorization import ADMIN_ROLE_ID
from domain.value_objects.mail import MailDestination
from tests.support.fake_dynamodb import MemoryTable

GUILD = "222222222222222222"
CHANNEL = "333333333333333333"
USER = "555555555555555555"


class MailCommandServiceTests(unittest.TestCase):
    """モーダル表示では送信処理や権限取得を行わないことを確認する。"""

    def setUp(self):
        """実Repositoryと差し替え可能な表示変換を用意する。"""
        self.table = MemoryTable()
        self.store = MailRepository(table=self.table)
        self.destination = MailDestination(GUILD, CHANNEL)
        self.store.configure(self.destination, "111111111111111111")
        self.gateway = Mock()
        self.render = Mock()
        self.service = MailCommandService(
            self.store, self.gateway, lambda: GUILD, [GUILD], render_modal=self.render
        )

    def test_open_modal_checks_destination_without_posting_or_history(self):
        """窓口確認後に表示変換し、Bot通信や送信履歴作成を行わない。"""
        result = self.service.open_modal(USER, GUILD, CHANNEL)
        self.assertIs(result, self.render.return_value)
        self.render.assert_called_once_with(USER, GUILD, CHANNEL)
        self.gateway.assert_not_called()
        self.assertEqual(self.gateway.mock_calls, [])
        self.assertEqual(len(self.table.items), 1)

    def test_unconfigured_or_disallowed_destination_does_not_render(self):
        """窓口が無効なら入力画面を表示しない。"""
        for destination in [None, MailDestination(CHANNEL, CHANNEL)]:
            self.service.store = Mock()
            self.service.store.destination.return_value = destination
            with (
                self.subTest(destination=destination),
                self.assertRaises(InvalidCommand),
            ):
                self.service.open_modal(USER, GUILD, CHANNEL)
        self.render.assert_not_called()

    def test_management_is_limited_to_aitc_role_holder(self):
        """指定ロールがない場合や別サーバーでは設定を変更できない。"""
        for guild, roles in [(GUILD, []), (CHANNEL, [ADMIN_ROLE_ID])]:
            with (
                self.subTest(guild=guild, roles=roles),
                self.assertRaises(InvalidCommand),
            ):
                self.service.configure(
                    guild, roles, self.destination, "999999999999999999"
                )
        self.gateway.validate.assert_not_called()
        self.assertEqual(self.store.destination(), self.destination)

    def test_management_can_configure_another_allowed_guild(self):
        """AITCの管理者が別の許可済みサーバーを送信先に設定できる。"""
        destination = MailDestination("444444444444444444", CHANNEL)
        service = MailCommandService(
            self.store,
            self.gateway,
            lambda: GUILD,
            [GUILD, destination.guild_id],
            render_modal=self.render,
        )
        service.configure(GUILD, [ADMIN_ROLE_ID], destination, "333333333333333333")
        self.gateway.validate.assert_called_once_with(destination)
        self.assertEqual(self.store.destination(), destination)

    def test_configuration_validates_destination_and_rejects_older_revision(self):
        """検証済みの最新設定を保存し、古い操作による巻き戻しを拒否する。"""
        latest = MailDestination(GUILD, "666666666666666666")
        self.assertEqual(
            self.service.configure(
                GUILD, [ADMIN_ROLE_ID], latest, "333333333333333333"
            ),
            "問い合わせ先を設定しました。",
        )
        self.gateway.validate.assert_called_once_with(latest)
        with self.assertRaises(InvalidCommand):
            self.service.configure(
                GUILD, [ADMIN_ROLE_ID], self.destination, "222222222222222222"
            )
        self.assertEqual(self.store.destination(), latest)

    def test_invalid_destination_is_not_saved(self):
        """許可外のサーバーや投稿権限の不足時は窓口を変更しない。"""
        with self.assertRaises(InvalidCommand):
            self.service.configure(
                GUILD,
                [ADMIN_ROLE_ID],
                MailDestination(CHANNEL, CHANNEL),
                "333333333333333333",
            )
        self.gateway.validate.assert_not_called()
        self.gateway.validate.side_effect = InvalidCommand("投稿権限がありません。")
        with self.assertRaises(InvalidCommand):
            self.service.configure(
                GUILD,
                [ADMIN_ROLE_ID],
                MailDestination(GUILD, "666666666666666666"),
                "333333333333333333",
            )
        self.assertEqual(self.store.destination(), self.destination)
