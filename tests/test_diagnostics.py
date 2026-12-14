"""Standard LogRecords, exception traces and unchanged failure recovery."""
from dataclasses import replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lambda"))
from adapters import aws_runtime as runtime
from adapters.config import Config
from adapters.inbound import command_worker_handler as worker, gatcha_scheduler_handler as scheduler
from adapters.inbound.sqs.messages import prepare
from adapters.outbound.discord import transport
from adapters.outbound.dynamodb import GatchaRepositories
from application.dto.gatcha_scheduler_dto import GatchaSchedulerInput
from application.services.result_notifier import ResultNotifier
from application.usecases.gatcha_scheduler_usecase import GatchaSchedulerUseCase
from botocore.exceptions import ClientError
from composition import build_service
from domain.entities.timer import Timer
from domain.errors import Retryable, UnknownDelivery
from domain.value_objects.history_status import HistoryStatus as Status
from domain.value_objects.schedule_slot import ScheduleSlot
from fake_dynamodb import MemoryTable
import test_gatcha as fixtures
from test_gatcha import APP, SOURCE, DEST, CHANNEL, NOW, add_work, interaction, job
from test_interactions import interactions, event_for
from worker_helpers import process

JOB = "777777777777777777"


def sqs_record(body, message_id="sqs-record"):
    return {"messageId": message_id, "eventSource": "aws:sqs", "body": body}


class LoggingBoundaryTests(unittest.TestCase):
    def test_normal_flow_logs_completions_without_job_or_automatic_context_fields(self):
        repositories, queue = GatchaRepositories(table=MemoryTable()), Mock()
        service = build_service(repositories, transport.Discord("test-token"), Mock(), SOURCE, {SOURCE},
                                "https://example.com", clock=lambda: NOW)
        with patch.object(runtime, "aws", return_value=(repositories, queue, None)), \
             patch("composition.worker_service", return_value=service), \
             patch("adapters.inbound.sqs.messages.time.time", return_value=NOW), \
             patch.dict(os.environ, GATCHA_QUEUE_URL="queue", ALLOWED_GUILD_IDS=SOURCE), \
             patch.object(transport, "request", side_effect=[(204, b""), (200, b"{}")]), \
             self.assertLogs(level="INFO") as captured:
            self.assertEqual(interactions.lambda_handler(event_for(interaction(name="ping")), None)["statusCode"], 202)
            body = queue.send_message.call_args.kwargs["MessageBody"]
            self.assertEqual(worker.lambda_handler({"Records": [sqs_record(body)]}, None), {"batchItemFailures": []})
        self.assertEqual([r.getMessage() for r in captured.records], [
            "Command intake completed", "Interaction request completed", "Result notification completed",
            "Command batch processing completed",
        ])
        for record in captured.records:
            self.assertEqual(record.levelname, "INFO")
            self.assertTrue({"job_id", "message_id", "request_id", "stage"}.isdisjoint(vars(record)))
        self.assertEqual(captured.records[-1].processed_count, 1)
        self.assertEqual(captured.records[-1].failed_count, 0)

    def test_malformed_record_is_isolated_and_exception_trace_is_logged(self):
        message = prepare(interaction(name="ping"), Config(APP, b"", frozenset({SOURCE})), now=NOW)
        service = Mock()
        batch = [sqs_record(json.dumps(message)), sqs_record("{", "invalid-record")]
        with patch.object(runtime, "aws", return_value=(None, None, None)), \
             patch("composition.worker_service", return_value=service), \
             patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE), self.assertLogs(level="INFO") as captured:
            self.assertEqual(worker.lambda_handler({"Records": batch}, None),
                             {"batchItemFailures": [{"itemIdentifier": "invalid-record"}]})
        failure = captured.records[0]
        self.assertEqual(failure.getMessage(), "Command record processing failed")
        self.assertIs(failure.exc_info[0], json.JSONDecodeError)
        self.assertIn("Traceback", captured.output[0])
        service.execute.assert_called_once()

    def test_initialization_error_is_logged_and_original_exception_is_reraised(self):
        error = ClientError({"Error": {"Code": "AccessDeniedException", "Message": "example provider failure"}}, "Query")
        with patch.object(runtime, "aws", side_effect=error), self.assertLogs(level="ERROR") as captured:
            with self.assertRaises(ClientError) as caught:
                worker.lambda_handler({"Records": []}, None)
        self.assertIs(caught.exception, error)
        self.assertEqual(captured.records[0].getMessage(), "Command worker initialization failed")
        self.assertIn("AccessDeniedException", captured.output[0])
        self.assertIn("example provider failure", captured.output[0])
        self.assertIn("Traceback", captured.output[0])

    def test_retryable_error_is_warning_with_original_message_and_trace(self):
        message = prepare(interaction(name="ping"), Config(APP, b"", frozenset({SOURCE})), now=NOW)
        for reason in ("discord_rate_limit", "discord_read_5xx", "preparation_budget", "guild_busy"):
            service = Mock()
            service.execute.side_effect = Retryable(reason)
            with self.subTest(reason=reason), patch.object(runtime, "aws", return_value=(None, None, None)), \
                 patch("composition.worker_service", return_value=service), patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE), \
                 self.assertLogs(level="WARNING") as captured:
                self.assertEqual(worker.lambda_handler({"Records": [sqs_record(json.dumps(message))]}, None),
                                 {"batchItemFailures": [{"itemIdentifier": "sqs-record"}]})
            self.assertEqual(captured.records[0].levelname, "WARNING")
            self.assertIn("Retryable: " + reason, captured.output[0])
            self.assertIsNotNone(captured.records[0].exc_info[2])

    def test_invalid_sqs_event_is_logged_before_initialization(self):
        with patch.object(runtime, "aws") as aws, self.assertLogs(level="ERROR") as captured:
            with self.assertRaisesRegex(RuntimeError, "worker_invalid_event"):
                worker.lambda_handler({"Records": "invalid"}, None)
        self.assertEqual(captured.records[0].getMessage(), "Invalid SQS event")
        aws.assert_not_called()


class DiscordLoggingTests(unittest.TestCase):
    def test_http_failures_include_operation_extra_and_exception_trace(self):
        for status, body, error in ((429, b'{"retry_after":2.5}', Retryable),
                                    (503, b'{}', UnknownDelivery), (200, b'[1]', UnknownDelivery)):
            with self.subTest(status=status), patch.object(transport, "request", return_value=(status, body)), \
                 self.assertLogs(level="WARNING") as captured, self.assertRaises(error):
                transport.Discord("test-token").post(job(), {"content": "example work"})
            record = captured.records[0]
            self.assertEqual((record.operation, record.method, record.http_status), ("public_post", "POST", status))
            self.assertIs(record.exc_info[0], error)
            self.assertIn("Traceback", captured.output[0])
            if status == 429:
                self.assertEqual(record.retry_after_seconds, 2.5)

    def test_metadata_is_passed_to_standard_extra_without_allowlist_filtering(self):
        with patch.object(transport, "request", return_value=(429, b'{"code":"custom-code","retry_after":"custom-wait"}')), \
             self.assertLogs(level="WARNING") as captured, self.assertRaises(Retryable):
            transport.Discord("test-token").call("GET", "/example", operation="custom/operation")
        record = captured.records[0]
        self.assertEqual(record.operation, "custom/operation")
        self.assertEqual(record.discord_code, "custom-code")
        self.assertEqual(record.retry_after_seconds, "custom-wait")

    def test_network_failure_keeps_underlying_exception_in_logged_trace(self):
        connection = Mock()
        connection.request.side_effect = OSError("example connection failure")
        with patch.object(transport, "HTTPSConnection", return_value=connection), \
             self.assertLogs(level="WARNING") as captured, self.assertRaises(Retryable):
            transport.Discord("test-token").message(CHANNEL, JOB)
        self.assertIn("OSError: example connection failure", captured.output[0])
        self.assertIn("Retryable: read_transport", captured.output[0])


class RecoveryLoggingTests(unittest.TestCase):
    def fixture(self):
        fixture = fixtures.DeliveryTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        add_work(fixture.store)
        return fixture

    def test_unknown_routes_log_error_and_preserve_no_resend_behavior(self):
        for cause in ("send_unknown", "storage_failure", "expired_sending", "expired_details"):
            with self.subTest(cause=cause):
                fixture = self.fixture()
                value = job(job_id=JOB)
                if cause.startswith("expired"):
                    fixture.repositories.gatcha_history.update(value,
                        status=Status.DETAILS_SENDING if cause == "expired_details" else Status.SENDING, leaseUntil=NOW - 1)
                else:
                    fixture.discord.post.side_effect = (UnknownDelivery if cause == "send_unknown" else RuntimeError)("example send failure")
                with self.assertLogs(level="ERROR") as captured:
                    process(fixture.service, value)
                    process(fixture.service, value)
                self.assertTrue(all(r.business_status == "UNKNOWN" for r in captured.records))
                if not cause.startswith("expired"):
                    self.assertIn("example send failure", captured.output[0])
                    self.assertIsNotNone(captured.records[0].exc_info)
                self.assertEqual(fixture.discord.post.call_count, 0 if cause.startswith("expired") else 1)
                self.assertEqual(fixture.state(JOB), "UNKNOWN")

    def test_notification_retries_and_expiration_do_not_reapply_business_operation(self):
        fixture = self.fixture()
        value = job("channel_add", job_id=JOB, guild=SOURCE)
        fixture.discord.reply.side_effect = UnknownDelivery("example notification failure")
        with self.assertLogs(level="WARNING") as captured, self.assertRaises(Retryable):
            process(fixture.service, value)
        self.assertIn("example notification failure", captured.output[0])
        self.assertEqual(captured.records[0].business_status, "SUCCESS")
        fixture.service.notifier.clock = lambda: NOW + 891
        with self.assertLogs(level="WARNING") as captured:
            process(fixture.service, value)
        self.assertIn("expired", captured.records[0].getMessage())
        self.assertEqual(captured.records[0].business_status, "SUCCESS")
        fixture.discord.reply.assert_called_once()
        fixture.discord.channel.assert_called_once()
        self.assertEqual(fixture.state(JOB), "SUCCESS")

    def test_notification_expiration_preserves_each_business_result(self):
        for status in (Status.SUCCESS, Status.FAILED, Status.EXPIRED):
            execution, responder = Mock(), Mock()
            execution.read.return_value = SimpleNamespace(notification_text="example", completion_status=status)
            with self.subTest(status=status), self.assertLogs(level="WARNING") as captured:
                ResultNotifier(responder, clock=lambda: NOW + 891).send(job(), execution)
            self.assertEqual(captured.records[0].business_status, status.value)
            responder.reply.assert_not_called()

    def test_scheduler_partial_failure_logs_completed_count_and_reraises(self):
        stamp = datetime(2026, 12, 7, tzinfo=timezone.utc)
        timer = Timer(guild_id=SOURCE, active=True, version="v1", channel_id=CHANNEL,
                      source_guild_id=SOURCE, slots=(ScheduleSlot(day=0, hour=9),))
        timers, queue = Mock(), Mock()
        timers.list_active.return_value = [timer, replace(timer, guild_id=DEST)]
        error = RuntimeError("example enqueue failure")
        queue.enqueue.side_effect = [None, error]
        service = GatchaSchedulerUseCase(timers=timers, queue=queue, guild_ids=frozenset({SOURCE, DEST}),
                                        clock=lambda: stamp.timestamp())
        with self.assertLogs(level="ERROR") as captured, self.assertRaises(RuntimeError) as caught:
            service.execute(GatchaSchedulerInput(stamp))
        self.assertIs(caught.exception, error)
        self.assertEqual(captured.records[0].queued_count, 1)
        self.assertIn("example enqueue failure", captured.output[0])
        self.assertNotIn("job_id", vars(captured.records[0]))

    def test_scheduler_initialization_error_keeps_original_exception(self):
        error = RuntimeError("example scheduler initialization failure")
        with patch.object(runtime, "settings", side_effect=error), self.assertLogs(level="ERROR") as captured:
            with self.assertRaises(RuntimeError) as caught:
                scheduler.lambda_handler({}, None)
        self.assertIs(caught.exception, error)
        self.assertIn("example scheduler initialization failure", captured.output[0])


if __name__ == "__main__":
    unittest.main()
