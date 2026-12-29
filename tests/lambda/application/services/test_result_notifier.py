"""Tests for lambda/application/services/result_notifier.py."""

from types import SimpleNamespace
from unittest.mock import Mock
from application.services.result_notifier import ResultNotifier
from domain.value_objects.history_status import HistoryStatus as Status
from tests.support.gatcha import NOW, job, CHANNEL, DEST
from tests.support.diagnostics import RecoveryLoggingFixture
from domain.entities.job_history import JobHistory
from ports.execution import NotificationExecution
from ports.interaction_responder import InteractionResponder
from tests.support.port_boundaries import ConsumerContractFixture
from tests.support.dependency_rules import assert_inward_dependencies
import unittest


class RecoveryLoggingTests(RecoveryLoggingFixture):
    def test_notification_expiration_preserves_each_business_result(self):
        for status in (Status.SUCCESS, Status.FAILED, Status.EXPIRED):
            execution, responder = Mock(), Mock()
            execution.read.return_value = SimpleNamespace(
                notification_text="example", completion_status=status
            )
            with (
                self.subTest(status=status),
                self.assertLogs(level="WARNING") as captured,
            ):
                ResultNotifier(responder, clock=lambda: NOW + 891).send(
                    job(), execution
                )
            self.assertEqual(captured.records[0].business_status, status.value)
            responder.reply.assert_not_called()


class ConsumerContractTests(ConsumerContractFixture):
    def test_renderer_uses_saved_text_only_for_successful_replies(self):
        for status in (Status.SUCCESS, Status.FAILED, Status.EXPIRED):
            with self.subTest(status=status):
                execution = Mock(spec_set=NotificationExecution)
                execution.read.return_value = JobHistory(
                    job_id="job1",
                    timestamp=NOW * 1000,
                    guild_id=DEST,
                    channel_id=CHANNEL,
                    status=Status.NOTIFYING,
                    notification_text="保存済みの本文",
                    completion_status=status,
                )
                responder = Mock(spec_set=InteractionResponder)
                payload, files = (
                    {"flags": 32768, "components": []},
                    ({"filename": "image.png", "data": b"image"},),
                )
                renderer = Mock(return_value=(payload, files))
                message = job()
                message["action"] = {"command": "zako", "sub_command": ""}
                ResultNotifier(
                    responder, renderers={"zako": renderer}, clock=lambda: NOW
                ).send(message, execution)
                if status == Status.SUCCESS:
                    renderer.assert_called_once_with("保存済みの本文")
                    self.assertEqual(responder.reply.call_args.args[1], payload)
                    self.assertEqual(responder.reply.call_args.kwargs["files"], files)
                else:
                    renderer.assert_not_called()
                    self.assertEqual(
                        responder.reply.call_args.args[1]["content"], "保存済みの本文"
                    )
                    self.assertNotIn("files", responder.reply.call_args.kwargs)
                execution.complete_notification.assert_called_once_with(status)

    def test_notification_needs_only_its_own_execution_contract(self):
        for expired in (False, True):
            with self.subTest(expired=expired):
                execution = Mock(spec_set=NotificationExecution)
                execution.read.return_value = JobHistory(
                    job_id="job1",
                    timestamp=NOW * 1000,
                    guild_id=DEST,
                    channel_id=CHANNEL,
                    status=Status.NOTIFYING,
                    notification_text="結果",
                    completion_status=Status.SUCCESS,
                )
                responder = Mock(spec_set=InteractionResponder)
                ResultNotifier(
                    responder, clock=lambda: NOW + (891 if expired else 0)
                ).send(job(), execution)
                if expired:
                    execution.abandon_notification.assert_called_once()
                    responder.reply.assert_not_called()
                else:
                    execution.complete_notification.assert_called_once_with(
                        Status.SUCCESS
                    )
                    responder.reply.assert_called_once()


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "application/services/result_notifier.py",
            {"adapters", "botocore", "boto3", "composition"},
        )
