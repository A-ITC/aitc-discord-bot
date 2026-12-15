"""Tests for lambda/application/usecases/command_intake_usecase.py."""
from dataclasses import replace
from domain.errors import Retryable
from tests.support.application_usecases import CommandIntakeUseCaseFixture
import unittest
import subprocess
import sys
from tests.support.paths import LAMBDA
from tests.support.dependency_rules import assert_inward_dependencies


class CommandIntakeUseCaseTests(CommandIntakeUseCaseFixture):
    def test_acknowledges_before_resolving_history_and_queueing(self):
        output = self.usecase.execute(self.request)
        self.assertEqual(self.events, ["ack", "history", "receive", "enqueue"])
        self.assertEqual(output.status, "queued")
        self.assertTrue(output.newly_acknowledged)
        self.queue.enqueue.assert_called_once_with(self.request.message)
        self.assertEqual(self.responder.acknowledge.call_args.args[1], {"type": 5})
        identity = self.history.receive.call_args.args[0]
        self.assertFalse(hasattr(identity, "token"))
        self.assertNotIn("private-token", repr(identity))

    def test_callback_failure_never_accesses_history_or_queue(self):
        self.responder.acknowledge.side_effect = Retryable("callback")
        with self.assertRaises(Retryable):
            self.usecase.execute(self.request)
        self.factory.assert_not_called()
        self.queue.enqueue.assert_not_called()

    def test_non_public_receipt_keeps_the_original_response_private(self):
        self.usecase.execute(replace(self.request, public_reply=False))
        self.assertEqual(self.responder.acknowledge.call_args.args[1],
                         {"type": 5, "data": {"flags": 64}})

    def test_history_failure_is_reported_after_acknowledgement(self):
        self.factory.side_effect = RuntimeError("storage")
        output = self.execute_with_failure()
        self.assertEqual(output.status, "receipt_failed")
        self.queue.enqueue.assert_not_called()
        self.responder.reply.assert_called_once()
        self.assertEqual(self.events, ["ack"])

    def test_failed_receipt_records_non_retryable_intake_failure(self):
        self.history.receive.side_effect = RuntimeError("storage")
        self.history.record_intake_failure.return_value = True
        self.assertEqual(self.execute_with_failure().status, "receipt_failed")
        self.assertFalse(self.history.record_intake_failure.call_args.kwargs["retry"])
        self.queue.enqueue.assert_not_called()

    def test_unknown_enqueue_result_does_not_overwrite_worker_outcome(self):
        self.queue.enqueue.side_effect = RuntimeError("accepted but response lost")
        self.history.record_intake_failure.return_value = False
        output = self.execute_with_failure()
        self.assertEqual(output.status, "enqueue_unknown")
        self.assertTrue(self.history.record_intake_failure.call_args.kwargs["retry"])
        self.responder.reply.assert_not_called()

    def test_duplicate_callback_never_replaces_existing_response_on_intake_failure(self):
        self.responder.acknowledge.side_effect = None
        self.responder.acknowledge.return_value = False
        self.queue.enqueue.side_effect = RuntimeError("queue")
        self.history.record_intake_failure.return_value = True
        output = self.execute_with_failure()
        self.assertFalse(output.newly_acknowledged)
        self.responder.reply.assert_not_called()


class IntakeLoggingTests(CommandIntakeUseCaseFixture):
    def test_logs_include_exception_details(self):
        self.queue.enqueue.side_effect = RuntimeError("private-token")
        self.history.record_intake_failure.return_value = True
        with self.assertLogs("application.usecases.command_intake_usecase", "ERROR") as logs:
            self.usecase.execute(self.request)
        self.assertIn("RuntimeError: private-token", str(logs.output))
        self.assertIsNotNone(logs.records[0].exc_info)


class UseCaseDependencyTests(unittest.TestCase):
    def test_imports_without_aws_discord_adapters_or_environment_configuration(self):
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from application.usecases.command_intake_usecase import CommandIntakeUseCase; "
            ''
            "assert not any(name.split('.')[0] in "
            "{'boto3', 'botocore', 'cryptography', 'adapters', 'discord_bot', 'composition'} "
            "for name in sys.modules)"
        )
        subprocess.run([sys.executable, "-c", code, str(LAMBDA)], check=True, capture_output=True, text=True)


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(self, 'application/usecases/command_intake_usecase.py', {'adapters', 'botocore', 'boto3', 'composition'})
