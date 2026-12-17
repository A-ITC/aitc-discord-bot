"""Tests for lambda/application/usecases/command_execution_usecase.py."""
from dataclasses import replace
from domain.errors import Retryable
from tests.support.application_usecases import CommandExecutionUseCaseFixture
import unittest
import subprocess
import sys
from tests.support.paths import LAMBDA
from tests.support.dependency_rules import assert_inward_dependencies


class CommandExecutionUseCaseTests(CommandExecutionUseCaseFixture):
    def test_manages_acknowledgement_receipt_execution_and_final_notification(self):
        from tests.support.application_usecases import CommandExecutorFixture
        from domain.value_objects.history_status import HistoryStatus
        executor = CommandExecutorFixture()
        executor.setUp()
        executor.events = self.events
        executor.execution.events = self.events
        self.usecase.executor = lambda: executor.usecase

        output = self.usecase.execute(self.request)

        self.assertEqual(self.events, ['ack', 'history', 'receive', 'claim', 'operation', 'notify'])
        self.assertEqual(output.status, 'completed')
        self.assertIs(executor.execution.record.status, HistoryStatus.SUCCESS)
        executor.operation.assert_called_once()
        executor.notifier.send.assert_called_once()

    def test_acknowledges_then_receives_then_executes(self):
        output = self.usecase.execute(self.request)
        self.assertEqual(self.events, ["ack", "history", "receive", "execute"])
        self.assertEqual(output.status, "completed")
        self.service.execute.assert_called_once_with(self.request.command, retry_unexpected=False)
        self.assertNotIn("private-token", repr(self.request))

    def test_callback_failure_does_not_resolve_dependencies(self):
        self.responder.acknowledge.side_effect = Retryable("callback")
        with self.assertRaises(Retryable):
            self.usecase.execute(self.request)
        self.factory.assert_not_called()
        self.service.execute.assert_not_called()

    def test_message_menu_keeps_private_acknowledgement(self):
        self.usecase.execute(replace(self.request, public_reply=False))
        self.assertEqual(self.responder.acknowledge.call_args.args[1], {"type": 5, "data": {"flags": 64}})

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
        with self.assertLogs("application.usecases.command_execution_usecase", "ERROR") as logs:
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
        self.service.execute.side_effect = [Retryable("rate_limit", retry_after=1), None]
        self.assertEqual(self.usecase.execute(self.request).status, "completed")
        self.usecase.sleep.assert_called_once_with(1)

    def test_last_rate_limit_does_not_send_immediate_failure_notification(self):
        self.service.execute.side_effect = [Retryable('read'), Retryable('read'),
                                           Retryable('rate_limit', retry_after=1)]
        self.assertEqual(self.usecase.execute(self.request).status, 'incomplete')
        self.assertEqual(self.service.execute.call_count, 3)

    def test_low_remaining_time_skips_business_operation(self):
        self.usecase.remaining_millis = lambda: 8000
        self.assertEqual(self.usecase.execute(self.request).status, "completed")
        self.service.execute.assert_called_once_with(self.request.command, exhausted=True, retry_unexpected=False)

    def test_no_remaining_time_leaves_history_for_recovery(self):
        self.usecase.remaining_millis = lambda: 1000
        self.assertEqual(self.usecase.execute(self.request).status, "incomplete")
        self.service.execute.assert_not_called()


class UseCaseDependencyTests(unittest.TestCase):
    def test_imports_without_aws_discord_adapters_or_environment_configuration(self):
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from application.usecases.command_execution_usecase import CommandExecutionUseCase; "
            ''
            "assert not any(name.split('.')[0] in "
            "{'boto3', 'botocore', 'cryptography', 'adapters', 'discord_bot', 'composition'} "
            "for name in sys.modules)"
        )
        subprocess.run([sys.executable, "-c", code, str(LAMBDA)], check=True, capture_output=True, text=True)


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(self, 'application/usecases/command_execution_usecase.py', {'adapters', 'botocore', 'boto3', 'composition'})
