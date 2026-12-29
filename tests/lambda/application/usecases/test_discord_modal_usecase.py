"""モーダル送信の仮応答・送信順序と失敗時の通知を検証する。"""

import subprocess
import sys
import unittest
from unittest.mock import Mock

from application.dto.discord_modal_usecase_dto import (
    DiscordModalUseCaseInput,
    DiscordModalUseCaseOutput,
)
from application.usecases.discord_modal_usecase import DiscordModalUseCase
from domain.errors import InvalidCommand, Retryable
from domain.value_objects.mail import Inquiry, MailCategory
from tests.support.dependency_rules import assert_inward_dependencies
from tests.support.paths import LAMBDA


class DiscordModalUseCaseTests(unittest.TestCase):
    """外部通信なしで送信サービスの呼び出しと応答を確認する。"""

    def setUp(self):
        """送信順序を記録する応答先と遅延取得用のサービスを用意する。"""
        self.events = []
        self.responder, self.service = Mock(), Mock()
        self.responder.acknowledge.side_effect = lambda *_: (
            self.events.append("ack") or True
        )
        self.service.send.side_effect = lambda *_: (
            self.events.append("send") or "送信しました"
        )
        self.responder.reply.side_effect = lambda *_, **__: self.events.append("reply")
        self.factory = Mock(
            side_effect=lambda: self.events.append("service") or self.service
        )
        self.usecase = DiscordModalUseCase(
            send_mail=self.factory, responder=self.responder
        )
        self.request = DiscordModalUseCaseInput(
            target={
                "id": "444444444444444444",
                "application_id": "111111111111111111",
                "token": "private-token",
            },
            inquiry=Inquiry(
                "444444444444444444",
                "555555555555555555",
                "送信者",
                "222222222222222222",
                "333333333333333333",
                123456,
                MailCategory.OTHER,
                "秘密の問い合わせ本文",
            ),
        )

    def test_acknowledges_before_loading_service_and_sends_private_reply(self):
        """サービスの取得より先に本人限定で仮応答する。"""
        output = self.usecase.execute(self.request)
        self.assertIsInstance(output, DiscordModalUseCaseOutput)
        self.assertEqual(self.events, ["ack", "service", "send", "reply"])
        self.assertEqual(
            self.responder.acknowledge.call_args.args[1]["data"]["flags"], 64
        )
        self.service.send.assert_called_once_with(self.request.inquiry)
        self.assertEqual(
            self.responder.reply.call_args.args[1],
            {
                "content": "送信しました",
                "allowed_mentions": {
                    "parse": [],
                },
            },
        )

    def test_duplicate_callback_does_not_load_service(self):
        """初回応答済みならサービスを取得せず、送信も通知もしない。"""
        self.responder.acknowledge.side_effect = None
        self.responder.acknowledge.return_value = False
        self.assertEqual(
            self.usecase.execute(self.request).status, "already_acknowledged"
        )
        self.factory.assert_not_called()
        self.responder.reply.assert_not_called()

    def test_callback_failure_does_not_load_service(self):
        """仮応答の通信が失敗したら送信へ進まない。"""
        self.responder.acknowledge.side_effect = Retryable("callback")
        with self.assertRaises(Retryable):
            self.usecase.execute(self.request)
        self.factory.assert_not_called()

    def test_business_rejection_is_reported_without_retry(self):
        """業務上の拒否理由を元返信へ通知し、再送しない。"""
        self.service.send.side_effect = InvalidCommand("未設定です")
        self.usecase.execute(self.request)
        self.service.send.assert_called_once()
        self.assertEqual(
            self.responder.reply.call_args.args[1]["content"], "未設定です"
        )

    def test_unexpected_failure_never_retries_or_logs_private_input(self):
        """成否不明の例外では自動再送せず、本文やTokenを記録しない。"""
        self.service.send.side_effect = RuntimeError(
            "秘密の問い合わせ本文 private-token"
        )
        with self.assertLogs(
            "application.usecases.discord_modal_usecase", "ERROR"
        ) as captured:
            self.usecase.execute(self.request)
        self.assertNotIn("秘密の問い合わせ本文", str(captured.output))
        self.assertNotIn("private-token", str(captured.output))
        self.assertIn(
            "送信済みの可能性", self.responder.reply.call_args.args[1]["content"]
        )
        self.service.send.assert_called_once()

    def test_notification_failure_never_sends_inquiry_again(self):
        """最終返信の失敗を返し、送信済みの問い合わせを再送しない。"""
        self.responder.reply.side_effect = Retryable("reply")
        with self.assertLogs("application.usecases.discord_modal_usecase", "ERROR"):
            self.assertEqual(
                self.usecase.execute(self.request).status, "notification_failed"
            )
        self.service.send.assert_called_once()


class DependencyDirectionTests(unittest.TestCase):
    """モーダルUsecaseがインフラや環境設定へ依存しないことを確認する。"""

    def test_imports_only_inward_dependencies(self):
        """外側の層を直接importしないことを検証する。"""
        assert_inward_dependencies(
            self,
            "application/usecases/discord_modal_usecase.py",
            {"adapters", "botocore", "boto3", "composition"},
        )

    def test_imports_without_infrastructure_or_environment(self):
        """単独importでインフラ初期化が発生しないことを検証する。"""
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from application.usecases.discord_modal_usecase import DiscordModalUseCase; "
            "assert not any(name.split('.')[0] in "
            "{'adapters', 'boto3', 'botocore', 'composition', 'cryptography'} for name in sys.modules)"
        )
        subprocess.run(
            [sys.executable, "-c", code, str(LAMBDA)],
            check=True,
            capture_output=True,
            text=True,
        )
