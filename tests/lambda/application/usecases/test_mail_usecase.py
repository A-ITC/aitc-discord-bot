"""問い合わせの送信・設定・重複防止を検証する。"""
import unittest
from unittest.mock import Mock

from adapters.outbound.dynamodb.mail_repository import MailRepository
from application.usecases.mail_usecase import MailUseCase
from domain.errors import ExternalOperationRejected, InvalidCommand, UnknownDelivery
from domain.services.gatcha_rules import ADMIN_ROLE_ID
from domain.value_objects.mail import Inquiry, MailCategory, MailDestination
from tests.support.fake_dynamodb import MemoryTable

GUILD = "222222222222222222"
CHANNEL = "333333333333333333"


class MailUseCaseTests(unittest.TestCase):
    """本文を保持せずに問い合わせを一度だけ送信することを確認する。"""

    def setUp(self):
        """実Repositoryとメモリー上のテーブルを組み合わせる。"""
        self.table = MemoryTable()
        self.store = MailRepository(table=self.table)
        self.destination = MailDestination(GUILD, CHANNEL)
        self.store.configure(self.destination, "111111111111111111")
        self.gateway = Mock()
        self.gateway.send.return_value = "777777777777777777"
        self.service = MailUseCase(self.store, self.gateway, lambda: GUILD, [GUILD])
        self.inquiry = Inquiry("444444444444444444", "555555555555555555", "送信者", GUILD,
                               CHANNEL, 123456, MailCategory.OTHER, "秘密の問い合わせ本文")

    def test_success_is_not_repeated_and_body_is_not_saved(self):
        """同じイベントの再処理で再送せず、本文を保存しない。"""
        for _ in range(2):
            self.assertIn("送信しました", self.service.send(self.inquiry))
        self.gateway.send.assert_called_once_with(self.inquiry, self.destination)
        history = self.table.get("MAIL_HISTORY", self.inquiry.interaction_id)
        self.assertEqual(history["message_id"], "777777777777777777")
        self.assertEqual(history["category"], "その他")
        self.assertNotIn(self.inquiry.body, str(self.table.items))
        self.assertNotIn(self.inquiry.body, repr(self.inquiry))

    def test_unknown_delivery_is_never_resent(self):
        """送信結果不明時は同じ本文を再送しない。"""
        self.gateway.send.side_effect = UnknownDelivery("transport")
        for _ in range(2):
            self.assertIn("自動再送は行いません", self.service.send(self.inquiry))
        self.gateway.send.assert_called_once()
        self.assertEqual(self.store.status(self.inquiry.interaction_id), "UNKNOWN")

    def test_hard_timeout_record_is_not_reclaimed(self):
        """投稿中に停止した履歴を再取得して投稿しない。"""
        self.store.claim(self.inquiry, self.destination)
        self.store.finish(self.inquiry.interaction_id, "SENDING")
        self.assertIn("自動再送は行いません", self.service.send(self.inquiry))
        self.gateway.send.assert_not_called()

    def test_validation_failure_is_definite_failure(self):
        """投稿前の権限エラーで投稿を行わない。"""
        self.gateway.validate.side_effect = InvalidCommand("no access")
        with self.assertLogs(level="WARNING"):
            self.assertIn("送信できません", self.service.send(self.inquiry))
        self.gateway.send.assert_not_called()
        self.assertEqual(self.store.status(self.inquiry.interaction_id), "FAILED")

    def test_discord_rejection_is_definite_failure(self):
        """Discordが明確に拒否した場合は失敗と記録する。"""
        self.gateway.send.side_effect = ExternalOperationRejected()
        with self.assertLogs(level="WARNING"):
            self.assertIn("送信できません", self.service.send(self.inquiry))
        self.assertEqual(self.store.status(self.inquiry.interaction_id), "FAILED")

    def test_latest_destination_is_used_and_old_config_is_rejected(self):
        """送信時の最新窓口を使い、古い設定操作で戻らない。"""
        latest = MailDestination(GUILD, "666666666666666666")
        self.service.configure(GUILD, [ADMIN_ROLE_ID], latest, "333333333333333333")
        with self.assertRaises(InvalidCommand):
            self.service.configure(GUILD, [ADMIN_ROLE_ID], self.destination, "222222222222222222")
        self.service.send(self.inquiry)
        self.gateway.send.assert_called_once_with(self.inquiry, latest)

    def test_management_is_limited_to_aitc_role_holder(self):
        """指定ロールがない場合や別サーバーでは設定を変更できない。"""
        for guild, roles in [(GUILD, []), (CHANNEL, [ADMIN_ROLE_ID])]:
            with self.subTest(guild=guild, roles=roles), self.assertRaises(InvalidCommand):
                self.service.configure(guild, roles, self.destination, "999999999999999999")
        self.gateway.validate.assert_not_called()

    def test_unconfigured_or_disallowed_destination_is_rejected(self):
        """未設定と許可外の窓口を拒否する。"""
        for destination in [None, MailDestination(CHANNEL, CHANNEL)]:
            self.service.store = Mock()
            self.service.store.destination.return_value = destination
            with self.subTest(destination=destination), self.assertRaises(InvalidCommand):
                self.service.destination()

    def test_body_validation(self):
        """空白だけの本文や上限超過を拒否する。"""
        from dataclasses import replace
        for body in ["", " \n\t", "あ" * 4001, None]:
            with self.subTest(body_type=type(body)), self.assertRaises(InvalidCommand):
                replace(self.inquiry, body=body)
        replace(self.inquiry, body="あ" * 4000)
