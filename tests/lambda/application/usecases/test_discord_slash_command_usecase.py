"""APPLICATION_COMMANDの受付と実行を検証する。"""

from dataclasses import replace
from unittest.mock import Mock
from application.dto.discord_slash_command_usecase_dto import (
    DiscordSlashCommandUseCaseInput,
    MailCommandRequest,
)
from domain.errors import InvalidCommand, Retryable
from domain.value_objects.mail import MailDestination
from tests.support.application_usecases import DiscordSlashCommandUseCaseFixture
import unittest
import subprocess
import sys
from tests.support.paths import LAMBDA
from tests.support.dependency_rules import assert_inward_dependencies


class DiscordSlashCommandUseCaseTests(DiscordSlashCommandUseCaseFixture):
    def test_manages_acknowledgement_receipt_execution_and_final_notification(self):
        from tests.support.application_usecases import CommandExecutorFixture
        from domain.value_objects.history_status import HistoryStatus

        executor = CommandExecutorFixture()
        executor.setUp()
        executor.events = self.events
        executor.execution.events = self.events
        self.usecase.executor = lambda: executor.usecase

        output = self.usecase.execute(self.request)

        self.assertEqual(
            self.events, ["ack", "history", "receive", "claim", "operation", "notify"]
        )
        self.assertEqual(output.status, "completed")
        self.assertIs(executor.execution.record.status, HistoryStatus.SUCCESS)
        executor.operation.assert_called_once()
        executor.notifier.send.assert_called_once()

    def test_acknowledges_then_receives_then_executes(self):
        output = self.usecase.execute(self.request)
        self.assertEqual(self.events, ["ack", "history", "receive", "execute"])
        self.assertEqual(output.status, "completed")
        self.service.execute.assert_called_once_with(
            self.request.command.command, retry_unexpected=False
        )
        self.assertNotIn("private-token", repr(self.request))

    def test_callback_failure_does_not_resolve_dependencies(self):
        self.responder.acknowledge.side_effect = Retryable("callback")
        with self.assertRaises(Retryable):
            self.usecase.execute(self.request)
        self.factory.assert_not_called()
        self.service.execute.assert_not_called()

    def test_message_menu_keeps_private_acknowledgement(self):
        self.usecase.execute(
            replace(
                self.request, command=replace(self.request.command, public_reply=False)
            )
        )
        self.assertEqual(
            self.responder.acknowledge.call_args.args[1],
            {"type": 5, "data": {"flags": 64}},
        )

    def test_receipt_failure_never_executes(self):
        self.history.receive.side_effect = RuntimeError("storage")
        self.assertEqual(self.execute_with_failure().status, "receipt_failed")
        self.service.execute.assert_not_called()
        self.responder.reply.assert_called_once()
        self.assertFalse(self.history.record_intake_failure.call_args.kwargs["retry"])

    def test_duplicate_receipt_failure_never_replaces_existing_response(self):
        self.responder.acknowledge.side_effect = None
        self.responder.acknowledge.return_value = False
        self.history.receive.side_effect = RuntimeError("storage")
        self.execute_with_failure()
        self.responder.reply.assert_not_called()

    def test_uncertain_failure_record_never_overwrites_response(self):
        self.history.receive.side_effect = RuntimeError("storage")
        self.history.record_intake_failure.side_effect = RuntimeError("storage")
        self.execute_with_failure()
        self.responder.reply.assert_not_called()

    def test_safe_retry_reuses_shared_execution(self):
        self.service.execute.side_effect = [Retryable("read"), None]
        self.assertEqual(self.usecase.execute(self.request).status, "completed")
        self.assertEqual(self.service.execute.call_count, 2)
        self.history.receive.assert_called_once()
        self.responder.acknowledge.assert_called_once()

    def test_retry_exhaustion_uses_reserved_time_for_failure_notification(self):
        self.service.execute.side_effect = [Retryable("read")] * 3 + [None]
        self.assertEqual(self.usecase.execute(self.request).status, "completed")
        self.assertEqual(self.service.execute.call_count, 4)
        self.assertTrue(self.service.execute.call_args.kwargs["exhausted"])

    def test_ambiguous_failure_is_never_retried_or_reported_as_known_failure(self):
        self.service.execute.side_effect = RuntimeError("private-token")
        with self.assertLogs(
            "application.usecases.discord_slash_command_usecase", "ERROR"
        ) as logs:
            self.assertEqual(self.usecase.execute(self.request).status, "incomplete")
        self.assertNotIn("private-token", str(logs.output))
        self.service.execute.assert_called_once()
        self.responder.reply.assert_not_called()

    def test_long_rate_limit_does_not_retry_early(self):
        self.service.execute.side_effect = Retryable("rate_limit", retry_after=60)
        self.assertEqual(self.usecase.execute(self.request).status, "incomplete")
        self.service.execute.assert_called_once()

    def test_rate_limit_wait_is_respected(self):
        from unittest.mock import Mock

        self.usecase.sleep = Mock()
        self.service.execute.side_effect = [
            Retryable("rate_limit", retry_after=1),
            None,
        ]
        self.assertEqual(self.usecase.execute(self.request).status, "completed")
        self.usecase.sleep.assert_called_once_with(1)

    def test_last_rate_limit_does_not_send_immediate_failure_notification(self):
        self.service.execute.side_effect = [
            Retryable("read"),
            Retryable("read"),
            Retryable("rate_limit", retry_after=1),
        ]
        self.assertEqual(self.usecase.execute(self.request).status, "incomplete")
        self.assertEqual(self.service.execute.call_count, 3)

    def test_low_remaining_time_skips_business_operation(self):
        self.usecase.remaining_millis = lambda: 8000
        self.assertEqual(self.usecase.execute(self.request).status, "completed")
        self.service.execute.assert_called_once_with(
            self.request.command.command, exhausted=True, retry_unexpected=False
        )

    def test_no_remaining_time_leaves_history_for_recovery(self):
        self.usecase.remaining_millis = lambda: 1000
        self.assertEqual(self.usecase.execute(self.request).status, "incomplete")
        self.service.execute.assert_not_called()


class MailCommandTests(DiscordSlashCommandUseCaseFixture):
    """mailも同じUsecaseで同期応答と仮応答を正しく使い分ける。"""

    def setUp(self):
        """問い合わせ先設定と表示要求用の依存を用意する。"""
        super().setUp()
        self.mail_service = Mock()
        self.mail_factory = Mock(
            side_effect=lambda: self.events.append("mail") or self.mail_service
        )
        self.usecase.mail_command = self.mail_factory
        message = self.request.command.message
        self.mail = MailCommandRequest(
            target={
                "id": message["id"],
                "application_id": message["application_id"],
                "token": message["token"],
            },
            user_id="555555555555555555",
            guild_id=message["guild_id"],
            channel_id=message["channel_id"],
            open_modal=True,
        )

    def test_modal_opens_without_acknowledgement_or_command_dependencies(self):
        """モーダルを初回応答として返し、通常コマンドの依存を解決しない。"""
        output = self.usecase.execute(DiscordSlashCommandUseCaseInput(self.mail))
        self.assertIs(output.response, self.mail_service.open_modal.return_value)
        self.assertEqual(self.events, ["mail"])
        self.mail_service.open_modal.assert_called_once_with(
            self.mail.user_id, self.mail.guild_id, self.mail.channel_id
        )
        self.responder.acknowledge.assert_not_called()
        self.factory.assert_not_called()
        self.service.execute.assert_not_called()

    def test_unconfigured_modal_returns_private_notice_without_acknowledgement(self):
        """表示前の業務エラーを同期応答用の案内へ変換する。"""
        self.mail_service.open_modal.side_effect = InvalidCommand("未設定です")
        output = self.usecase.execute(DiscordSlashCommandUseCaseInput(self.mail))
        self.assertEqual(output.message, "未設定です")
        self.assertIsNone(output.response)
        self.responder.acknowledge.assert_not_called()

    def test_configuration_acknowledges_before_resolving_mail_service(self):
        """本人限定の仮応答後に設定し、元返信で結果を通知する。"""
        destination = MailDestination(self.mail.guild_id, self.mail.channel_id)
        request = replace(
            self.mail, open_modal=False, destination=destination, roles=["admin"]
        )
        self.mail_service.configure.return_value = "設定しました"
        output = self.usecase.execute(DiscordSlashCommandUseCaseInput(request))
        self.assertEqual(self.events, ["ack", "mail"])
        self.assertEqual(output.status, "completed")
        self.mail_service.configure.assert_called_once_with(
            request.guild_id, ["admin"], destination, request.target["id"]
        )
        self.assertEqual(
            self.responder.acknowledge.call_args.args[1]["data"]["flags"], 64
        )
        self.assertEqual(
            self.responder.reply.call_args.args[1]["content"], "設定しました"
        )
        self.factory.assert_not_called()

    def test_duplicate_configuration_does_not_resolve_service(self):
        """初回応答済みの設定操作を再適用しない。"""
        self.responder.acknowledge.side_effect = None
        self.responder.acknowledge.return_value = False
        output = self.usecase.execute(
            DiscordSlashCommandUseCaseInput(replace(self.mail, open_modal=False))
        )
        self.assertEqual(output.status, "already_acknowledged")
        self.mail_factory.assert_not_called()
        self.responder.reply.assert_not_called()

    def test_invalid_configuration_notifies_after_acknowledgement_without_service(self):
        """変換時に見つかった不備は仮応答後に通知し、設定へ渡さない。"""
        request = replace(self.mail, open_modal=False, failure="引数が不正です")
        self.usecase.execute(DiscordSlashCommandUseCaseInput(request))
        self.assertEqual(self.events, ["ack"])
        self.assertEqual(
            self.responder.reply.call_args.args[1]["content"], "引数が不正です"
        )
        self.mail_factory.assert_not_called()


class UseCaseDependencyTests(unittest.TestCase):
    def test_imports_without_aws_discord_adapters_or_environment_configuration(self):
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from application.usecases.discord_slash_command_usecase import DiscordSlashCommandUseCase; "
            ""
            "assert not any(name.split('.')[0] in "
            "{'boto3', 'botocore', 'cryptography', 'adapters', 'discord_bot', 'composition'} "
            "for name in sys.modules)"
        )
        subprocess.run(
            [sys.executable, "-c", code, str(LAMBDA)],
            check=True,
            capture_output=True,
            text=True,
        )


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "application/usecases/discord_slash_command_usecase.py",
            {"adapters", "botocore", "boto3", "composition"},
        )
