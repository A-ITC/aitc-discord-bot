"""Standard LogRecords, exception traces and unchanged failure recovery."""
from dataclasses import replace
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import sys
import traceback
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lambda"))
from adapters import aws_runtime as runtime
from adapters.config import Config
from adapters.inbound import command_worker_handler as worker, gatcha_scheduler_handler as scheduler
from adapters.inbound.sqs.messages import prepare
from adapters.outbound.discord import transport
from adapters.outbound.ssm.bot_token_provider import bot_token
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
    def test_normal_flow_logs_redacted_input_and_completions_without_automatic_context(self):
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
            "Command intake completed", "Interaction request completed", "SQS message execution started",
            "Result notification completed",
            "Command batch processing completed",
        ])
        for record in captured.records:
            self.assertEqual(record.levelname, "INFO")
            self.assertTrue({"job_id", "message_id", "request_id", "stage"}.isdisjoint(vars(record)))
        self.assertEqual(captured.records[-1].processed_count, 1)
        self.assertEqual(captured.records[-1].failed_count, 0)
        input_record = captured.records[2]
        self.assertEqual(input_record.sqs_message_id, "sqs-record")
        expected = json.loads(body)
        expected["token"] = "[REDACTED]"
        self.assertEqual(input_record.sqs_body, expected)
        self.assertNotIn("test-token", repr([vars(record) for record in captured.records]))

    def test_malformed_record_is_isolated_and_exception_trace_is_logged(self):
        message = prepare(interaction(name="ping"), Config(APP, b"", frozenset({SOURCE})), now=NOW)
        service = Mock()
        batch = [sqs_record(json.dumps(message)), sqs_record("{", "invalid-record")]
        with patch.object(runtime, "aws", return_value=(None, None, None)), \
             patch("composition.worker_service", return_value=service), \
             patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE), self.assertLogs(level="INFO") as captured:
            self.assertEqual(worker.lambda_handler({"Records": batch}, None),
                             {"batchItemFailures": [{"itemIdentifier": "invalid-record"}]})
        failure, = [r for r in captured.records if r.getMessage() == "Command record processing failed"]
        self.assertEqual(failure.getMessage(), "Command record processing failed")
        self.assertIs(failure.exc_info[0], json.JSONDecodeError)
        self.assertIn("Traceback", logging.Formatter().format(failure))
        service.execute.assert_called_once()

    def test_execution_log_preserves_payload_and_masks_repeated_tokens_on_each_retry(self):
        message = prepare(interaction(name="ping"), Config(APP, b"", frozenset({SOURCE})), now=NOW)
        secret = "synthetic-interaction-token"
        message["token"] = secret
        message["data"]["options"] = {"example": f"prefix-{secret}-suffix"}
        service = Mock()
        service.execute.side_effect = Retryable("preparation_budget")
        event = {"Records": [sqs_record(json.dumps(message))]}
        with patch.object(runtime, "aws", return_value=(None, None, None)), \
             patch("composition.worker_service", return_value=service), \
             patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE), self.assertLogs(level="INFO") as captured:
            for _ in range(2):
                self.assertEqual(worker.lambda_handler(event, None),
                                 {"batchItemFailures": [{"itemIdentifier": "sqs-record"}]})
        started = [r for r in captured.records if r.getMessage() == "SQS message execution started"]
        self.assertEqual(len(started), 2)
        for record in started:
            self.assertEqual(record.levelname, "INFO")
            self.assertEqual(record.sqs_body["token"], "[REDACTED]")
            self.assertEqual(record.sqs_body["data"]["options"]["example"], "prefix-[REDACTED]-suffix")
        self.assertNotIn(secret, repr([vars(record) for record in captured.records]))
        request = service.execute.call_args.args[0]
        self.assertEqual(request.job, message)
        request.job["data"]["options"]["example"] = "changed after logging"
        self.assertEqual(started[-1].sqs_body["data"]["options"]["example"], "prefix-[REDACTED]-suffix")

    def test_scheduled_execution_logs_full_validated_body_before_running(self):
        message = job("auto", job_id=JOB, timer_version="v1")
        service = Mock()
        def execute(request):
            self.assertEqual(captured.records[0].getMessage(), "SQS message execution started")
            self.assertEqual(request.job, message)
        service.execute.side_effect = execute
        with patch.object(runtime, "aws", return_value=(None, None, None)), \
             patch("composition.worker_service", return_value=service), \
             patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE), self.assertLogs(level="INFO") as captured:
            self.assertEqual(worker.lambda_handler({"Records": [sqs_record(json.dumps(message))]}, None),
                             {"batchItemFailures": []})
        self.assertEqual(captured.records[0].sqs_body, message)
        self.assertNotIn("token", captured.records[0].sqs_body)

    def test_invalid_body_is_not_dumped_to_info_logs(self):
        message = prepare(interaction(name="ping"), Config(APP, b"", frozenset({SOURCE})), now=NOW)
        secret = "synthetic-invalid-field-secret"
        message["unexpected"] = secret
        service = Mock()
        with patch.object(runtime, "aws", return_value=(None, None, None)), \
             patch("composition.worker_service", return_value=service), \
             patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE), self.assertLogs(level="INFO") as captured:
            self.assertEqual(worker.lambda_handler({"Records": [sqs_record(json.dumps(message))]}, None),
                             {"batchItemFailures": [{"itemIdentifier": "sqs-record"}]})
        service.execute.assert_not_called()
        self.assertFalse(any(hasattr(record, "sqs_body") for record in captured.records))
        self.assertNotIn(secret, repr([vars(record) for record in captured.records]))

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

    def test_response_metadata_cannot_copy_provider_text_into_logs(self):
        with patch.object(transport, "request", return_value=(429, b'{"code":"custom-code","retry_after":"custom-wait"}')), \
             self.assertLogs(level="WARNING") as captured, self.assertRaises(Retryable):
            transport.Discord("test-token").call("GET", "/example", operation="custom/operation")
        record = captured.records[0]
        self.assertEqual(record.operation, "custom/operation")
        self.assertIsNone(record.discord_code)
        self.assertFalse(hasattr(record, "retry_after_seconds"))

    def test_network_failure_keeps_underlying_type_and_location_without_provider_text(self):
        connection = Mock()
        connection.request.side_effect = OSError("example connection failure")
        with patch.object(transport, "HTTPSConnection", return_value=connection), \
             self.assertLogs(level="WARNING") as captured, self.assertRaises(Retryable):
            transport.Discord("test-token").message(CHANNEL, JOB)
        self.assertNotIn("example connection failure", captured.output[0])
        self.assertIn("discord_request_failed (OSError)", captured.output[0])
        self.assertIn("connection.request", captured.output[0])
        self.assertIn("Retryable: read_transport", captured.output[0])

    def test_invalid_bot_tokens_are_rejected_before_http_and_by_the_ssm_provider(self):
        secret = "synthetic-bot-token"
        for token in (secret + "\n", secret + "\r", secret + " ", secret + "日本語", "", None, 123):
            with self.subTest(token=repr(token)), patch.object(transport, "request") as network, \
                 self.assertLogs(level="ERROR") as captured, self.assertRaisesRegex(ValueError, "invalid_bot_token"):
                transport.Discord(token).post(job(), {"content": "example"})
            network.assert_not_called()
            self.assertNotIn(secret, "\n".join(captured.output))
            session = Mock()
            session.client.return_value.get_parameter.return_value = {
                "Parameter": {"Type": "SecureString", "Value": token},
            }
            with patch.dict(os.environ, BOT_TOKEN_PARAMETER_NAME="/test/bot-token"), self.assertRaises(ValueError) as caught:
                bot_token(session)
            self.assertNotIn(secret, str(caught.exception))
        session.client.return_value.get_parameter.return_value["Parameter"]["Value"] = secret
        with patch.dict(os.environ, BOT_TOKEN_PARAMETER_NAME="/test/bot-token"):
            self.assertEqual(bot_token(session), secret)

    def test_credentials_in_exception_chains_and_notes_are_safe_in_worker_logs(self):
        bot_secret, interaction_secret = "synthetic-bot-token", "synthetic-interaction-token"
        cause = ValueError(f"Invalid header value {repr(('Bot ' + bot_secret).encode())}")
        cause.add_note(interaction_secret)
        failure = OSError(f"/webhooks/{APP}/{interaction_secret}/messages/@original")
        failure.__cause__ = cause
        failure.add_note(bot_secret)
        connection = Mock()
        connection.request.side_effect = failure
        fixture = fixtures.DeliveryTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        service = build_service(fixture.repositories, transport.Discord(bot_secret), fixture.lookup,
            SOURCE, {SOURCE, DEST}, "https://example.com", clock=lambda: NOW)
        message = prepare(interaction(name="ping"), Config(APP, b"", frozenset({SOURCE})), now=NOW)
        message["token"] = interaction_secret
        with patch.object(transport, "HTTPSConnection", return_value=connection), \
             patch.object(runtime, "aws", return_value=(None, None, None)), \
             patch("composition.worker_service", return_value=service), \
             patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE), self.assertLogs(level="WARNING") as captured:
            self.assertEqual(worker.lambda_handler({"Records": [sqs_record(json.dumps(message))]}, None),
                             {"batchItemFailures": [{"itemIdentifier": "sqs-record"}]})
        formatted = "\n".join(captured.output)
        # Check structured exception data as well as the human-readable output.
        structured = repr([vars(record) for record in captured.records])
        for secret in (bot_secret, interaction_secret, f"/webhooks/{APP}/", "Invalid header value"):
            self.assertNotIn(secret, formatted + structured)
        self.assertIn("discord_request_failed (OSError)", formatted)
        self.assertIn("discord_request_value_error", formatted)
        self.assertIn("connection.request", formatted)
        self.assertTrue(any(r.getMessage() == "Command processing will be retried" for r in captured.records))

    def test_unexpected_failure_is_safe_when_a_caller_logs_the_rethrown_exception(self):
        secret = "synthetic-bot-token"
        failure = TypeError(secret)
        failure.add_note(secret)
        with patch.object(transport, "request", side_effect=failure), \
             self.assertLogs(level="ERROR") as captured:
            try:
                transport.Discord(secret).post(job(), {"content": "example"})
            except TypeError as error:
                logging.getLogger(__name__).exception("Caller logged the failure")
                self.assertNotIn(secret, "".join(traceback.format_exception(error)))
            else:
                self.fail("Expected the transport failure to propagate")
        self.assertEqual(len(captured.records), 2)
        self.assertNotIn(secret, "\n".join(captured.output))

    def test_attachment_failure_does_not_expose_signed_url_or_nested_credentials(self):
        secret = "synthetic-signed-query"
        url = f"https://cdn.discordapp.com/attachments/{CHANNEL}/{JOB}/example.mp3?token={secret}"
        post = SimpleNamespace(attachments=[SimpleNamespace(url=url, is_gallery=False, size=1)])
        failure = OSError(url)
        failure.__context__ = ValueError(secret)
        with patch.object(transport, "request", side_effect=failure), self.assertLogs(level="WARNING") as captured:
            try:
                transport.Discord("test-token").attachments(post)
            except RuntimeError:
                logging.getLogger(__name__).exception("Caller logged the attachment failure")
            else:
                self.fail("Expected the attachment failure to propagate")
        self.assertNotIn(secret, "\n".join(captured.output))
        self.assertNotIn("cdn.discordapp.com", "\n".join(captured.output))

    def test_sensitive_provider_metadata_is_omitted_from_json_log_fields(self):
        secret = "synthetic-interaction-token"
        for delay in (secret, {"token": secret}, True, -1, float("inf"), float("nan"), 10 ** 1000):
            body = json.dumps({"code": {"token": secret}, "retry_after": delay}).encode()
            with self.subTest(delay=repr(delay)), patch.object(transport, "request", return_value=(429, body)), \
                 self.assertLogs(level="WARNING") as captured, self.assertRaises(Retryable):
                transport.Discord("test-token").reply(job(), {"content": "example"})
            self.assertNotIn(secret, repr([vars(record) for record in captured.records]))
            self.assertFalse(hasattr(captured.records[0], "retry_after_seconds"))


class RecoveryLoggingTests(unittest.TestCase):
    def fixture(self):
        fixture = fixtures.DeliveryTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        add_work(fixture.store)
        return fixture

    def test_scheduled_outcomes_are_distinct_from_batch_acknowledgement(self):
        cases = (("success", Status.SUCCESS, "completed"), ("timer_changed", Status.SKIPPED, "timer_changed"),
                 ("expired", Status.EXPIRED, "deadline_exceeded"), ("rejected", Status.FAILED, "not_delivered"),
                 ("unknown", Status.UNKNOWN, "discord_delivery_unknown"), ("retry", Status.RETRY, "retry_requested"))
        for cause, status, reason in cases:
            with self.subTest(cause=cause):
                fixture = self.fixture()
                fixture.timer()
                value = job("auto", job_id=JOB, timer_version="old" if cause == "timer_changed" else "v1")
                if cause == "expired":
                    value["deadline"] = NOW - 1
                    value["created_at"] = NOW - 300
                elif cause == "rejected":
                    fixture.discord.post.side_effect = transport.DiscordError(403, 50013)
                elif cause == "unknown":
                    fixture.discord.post.side_effect = UnknownDelivery("example send failure")
                elif cause == "retry":
                    fixture.discord.message.side_effect = Retryable("read_transport")
                with patch.object(runtime, "aws", return_value=(None, None, None)), \
                     patch("composition.worker_service", return_value=fixture.service), \
                     patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE), self.assertLogs(level="INFO") as captured:
                    response = worker.lambda_handler({"Records": [sqs_record(json.dumps(value))]}, None)
                expected = [{"itemIdentifier": "sqs-record"}] if cause == "retry" else []
                self.assertEqual(response, {"batchItemFailures": expected})
                outcome, = [r for r in captured.records if r.getMessage() == "Scheduled command processing ended"]
                self.assertEqual((outcome.business_status, outcome.reason), (status.value, reason))
                self.assertEqual(outcome.retry_required, cause == "retry")
                self.assertEqual(fixture.state(JOB), status.value)
                batch = captured.records[-1]
                self.assertEqual((batch.processed_count, batch.failed_count), (int(cause != "retry"), int(cause == "retry")))
                fixture.discord.reply.assert_not_called()
                if cause in ("success", "unknown"):
                    with self.assertLogs(level="INFO") as duplicate:
                        process(fixture.service, value)
                    self.assertEqual(duplicate.records[-1].business_status, status.value)
                    fixture.discord.post.assert_called_once()

    def test_outcome_read_failure_does_not_change_success_or_mask_retry(self):
        for retry in (False, True):
            with self.subTest(retry=retry):
                fixture = self.fixture()
                fixture.timer()
                value = job("auto", job_id=JOB, timer_version="v1")
                error = Retryable("read_transport")
                if retry:
                    fixture.discord.message.side_effect = error
                saved_read = fixture.repositories.gatcha_history.find_by_job
                def read(identity):
                    record = saved_read(identity)
                    if record is not None and record.status in (Status.SUCCESS, Status.RETRY):
                        raise RuntimeError("outcome read failed")
                    return record
                with patch.object(fixture.repositories.gatcha_history, "find_by_job", side_effect=read), \
                     self.assertLogs(level="ERROR") as captured:
                    if retry:
                        with self.assertRaises(Retryable) as caught:
                            process(fixture.service, value)
                        self.assertIs(caught.exception, error)
                    else:
                        process(fixture.service, value)
                self.assertEqual(captured.records[-1].getMessage(), "Scheduled command outcome could not be read")
                self.assertEqual(fixture.state(JOB), "RETRY" if retry else "SUCCESS")

    def test_busy_scheduled_job_preserves_the_saved_state_and_reports_retry(self):
        fixture = self.fixture()
        value = job("auto", job_id=JOB, timer_version="v1")
        fixture.repositories.gatcha_history.update(value, status=Status.SENDING, leaseUntil=NOW + 60)
        with self.assertLogs(level="WARNING") as captured, self.assertRaises(Retryable):
            process(fixture.service, value)
        outcome = captured.records[-1]
        self.assertEqual((outcome.business_status, outcome.reason, outcome.retry_required),
                         ("SENDING", "retry_requested", True))
        self.assertEqual(fixture.state(JOB), "SENDING")
        fixture.discord.post.assert_not_called()

    def test_missing_outcome_does_not_hide_the_original_storage_failure(self):
        fixture = self.fixture()
        value = job("auto", job_id=JOB, timer_version="v1")
        error = RuntimeError("claim failed")
        with patch.object(fixture.repositories.gatcha_history, "claim", side_effect=error), \
             self.assertLogs(level="WARNING") as captured, self.assertRaises(RuntimeError) as caught:
            process(fixture.service, value)
        self.assertIs(caught.exception, error)
        self.assertEqual(captured.records[-1].getMessage(), "Scheduled command outcome is unavailable")
        self.assertFalse(hasattr(captured.records[-1], "business_status"))

    def test_unknown_routes_log_error_and_preserve_no_resend_behavior(self):
        for cause in ("send_unknown", "storage_failure", "expired_sending", "expired_details"):
            with self.subTest(cause=cause):
                fixture = self.fixture()
                value = job(job_id=JOB)
                if cause.startswith("expired"):
                    fixture.repositories.gatcha_history.update(value,
                        status=Status.DETAILS_SENDING if cause == "expired_details" else Status.SENDING, leaseUntil=NOW - 1)
                else:
                    fixture.discord.reply.side_effect = (UnknownDelivery if cause == "send_unknown" else RuntimeError)("example send failure")
                with self.assertLogs(level="ERROR") as captured:
                    process(fixture.service, value)
                    process(fixture.service, value)
                self.assertTrue(all(r.business_status == "UNKNOWN" for r in captured.records))
                if not cause.startswith("expired"):
                    self.assertIn("example send failure", captured.output[0])
                    self.assertIsNotNone(captured.records[0].exc_info)
                self.assertEqual(fixture.discord.reply.call_count, 0 if cause.startswith("expired") else 1)
                fixture.discord.post.assert_not_called()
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
