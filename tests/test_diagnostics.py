"""Job correlation and safe diagnostics through real boundaries and state transitions."""
from dataclasses import replace
from datetime import datetime, timezone
import json
import logging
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
from application.support.diagnostics import context_fields, emit, log_context, logger
from application.usecases.gatcha_scheduler_usecase import GatchaSchedulerUseCase
from botocore.exceptions import ClientError
from composition import build_service
from domain.entities.timer import Timer
from domain.errors import Retryable, UnknownDelivery
from domain.value_objects.history_status import HistoryStatus as Status
from domain.value_objects.schedule_slot import ScheduleSlot
from fake_dynamodb import MemoryTable
import test_application_usecases as usecases
import test_gatcha as fixtures
from test_gatcha import APP, SOURCE, DEST, CHANNEL, NOW, SENT, add_work, interaction, job
from test_interactions import interactions, event_for
from worker_helpers import process

REQUEST = "11111111-2222-3333-4444-555555555555"
MESSAGE = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
OTHER_MESSAGE = "bbbbbbbb-cccc-dddd-eeee-ffffffffffff"
JOB = "777777777777777777"
SECRET = "private-token-content-profile"
SECRET_URL = "https://example.com/private?token=" + SECRET


def records(captured):
    return [json.loads(record.getMessage()) for record in captured.records]


def sqs_record(body, message_id=MESSAGE):
    return {"messageId": message_id, "eventSource": "aws:sqs", "body": body,
            "attributes": {"ApproximateReceiveCount": "3"}}


class CorrelationTests(unittest.TestCase):
    def test_invalid_sqs_event_fails_before_initialization_without_logging_input(self):
        for event in (None, {"Records": SECRET}, {"Records": [SECRET]}, {"Records": [{"messageId": []}]}):
            with self.subTest(event=event), patch.object(runtime, "aws") as aws, self.assertLogs(level="ERROR") as captured:
                with self.assertRaisesRegex(RuntimeError, "^worker_invalid_event$"):
                    worker.lambda_handler(event, None)
            self.assertEqual(records(captured)[0]["reason_code"], "invalid_event")
            self.assertNotIn(SECRET, str(records(captured)))
            aws.assert_not_called()

    def test_signed_intake_queue_worker_discord_and_notification_share_job_id(self):
        repositories, queue = GatchaRepositories(table=MemoryTable()), Mock()
        request = interaction(name="ping")
        service = build_service(repositories, transport.Discord(SECRET), Mock(), SOURCE, {SOURCE},
                                "https://example.com", clock=lambda: NOW)
        context = SimpleNamespace(aws_request_id=REQUEST, get_remaining_time_in_millis=lambda: 45000)
        old_level = transport.LOGGER.level
        transport.LOGGER.setLevel(logging.DEBUG)
        self.addCleanup(transport.LOGGER.setLevel, old_level)
        with patch.object(runtime, "aws", return_value=(repositories, queue, None)), \
             patch("composition.worker_service", return_value=service), \
             patch("adapters.inbound.sqs.messages.time.time", return_value=NOW), \
             patch.dict(os.environ, GATCHA_QUEUE_URL="queue", ALLOWED_GUILD_IDS=SOURCE), \
             patch.object(transport, "request", side_effect=[(204, b""), (200, b"{}")]), \
             self.assertLogs(level="DEBUG") as captured:
            self.assertEqual(interactions.lambda_handler(event_for(request), context)["statusCode"], 202)
            body = queue.send_message.call_args.kwargs["MessageBody"]
            self.assertEqual(worker.lambda_handler({"Records": [sqs_record(body)]}, context), {"batchItemFailures": []})
        logs = records(captured)
        stages = [r["stage"] for r in logs if r["event"] == "intake_stage_completed"]
        self.assertEqual(stages, ["acknowledged", "receipt_saved", "queued"])
        http = next(r for r in logs if r["event"] == "http_completed")
        self.assertEqual((http["http_status"], http["processing_status"], http["intake_status"]),
                         (202, "acknowledged", "queued"))
        operations = [r for r in logs if r["event"] == "discord_completed"]
        self.assertEqual([r["operation"] for r in operations], ["initial_callback", "result_notification"])
        notification = next(r for r in logs if r["event"] == "notification_completed")
        self.assertEqual(notification["business_status"], "SUCCESS")
        completed = next(r for r in logs if r["event"] == "record_completed")
        self.assertEqual((completed["processing_status"], completed["message_id"], completed["receive_count"]),
                         ("processed", MESSAGE, 3))
        self.assertEqual(completed["remaining_ms"], 45000)
        self.assertTrue(all(r["job_id"] == JOB and r["request_id"] == REQUEST for r in logs))
        self.assertNotIn(SECRET, str(logs))

    def test_invalid_records_do_not_inherit_validated_identifiers_or_log_the_body(self):
        message = prepare(interaction(name="ping"), Config(APP, b"", frozenset({SOURCE})), now=NOW)
        service = Mock()
        invalid = ("{" + SECRET, '{"token":"' + SECRET + '","kind":NaN}',
                   '{"kind":"command","kind":"scheduled","id":"' + SECRET_URL + '"}',
                   json.dumps({**message, "token": SECRET_URL}),
                   json.dumps({**message, "data": {"type": 1, "name": SECRET, "options": []}}))
        with patch.object(runtime, "aws", return_value=(None, None, None)), \
             patch("composition.worker_service", return_value=service), \
             patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE), self.assertLogs(level="INFO") as captured:
            good = sqs_record(json.dumps(message))
            worker.lambda_handler({"Records": [good]}, None)
            for body in invalid:
                result = worker.lambda_handler({"Records": [sqs_record(body, OTHER_MESSAGE)]}, None)
                self.assertEqual(result, {"batchItemFailures": [{"itemIdentifier": OTHER_MESSAGE}]})
        failures = [r for r in records(captured) if r["event"] == "record_failed"]
        self.assertEqual(len(failures), len(invalid))
        self.assertEqual({r["reason_code"] for r in failures}, {"invalid_json", "invalid_message"})
        self.assertTrue(all("job_id" not in r and "command" not in r and r["message_id"] == OTHER_MESSAGE for r in failures))
        self.assertNotIn(SECRET, str(records(captured)))
        service.execute.assert_called_once()

    def test_aws_initialization_is_diagnosed_and_whole_invocation_still_fails_safely(self):
        error = ClientError({"Error": {"Code": "AccessDeniedException", "Message": SECRET_URL},
                             "ResponseMetadata": {"RequestId": REQUEST, "HTTPHeaders": {"secret": SECRET}}}, "Query")
        with patch.object(runtime, "aws", side_effect=error), self.assertLogs(level="ERROR") as captured:
            with self.assertRaisesRegex(RuntimeError, "^worker_initialization_failed$") as caught:
                worker.lambda_handler({"Records": [sqs_record(SECRET)]}, SimpleNamespace(aws_request_id=REQUEST))
        record = records(captured)[0]
        self.assertEqual((record["stage"], record["aws_service"], record["aws_operation"], record["aws_error_code"]),
                         ("initialization", "dynamodb", "Query", "AccessDeniedException"))
        self.assertEqual(record["aws_request_id"], REQUEST)
        self.assertTrue(record["stack"])
        self.assertTrue(all(set(frame) == {"file", "line", "function"} for frame in record["stack"]))
        self.assertNotIn(SECRET, str(records(captured)) + str(caught.exception))
        self.assertTrue(caught.exception.__suppress_context__)

    def test_business_retry_reasons_and_aws_metadata_survive_worker_boundary(self):
        cases = [(Retryable(reason), reason) for reason in ("discord_rate_limit", "discord_read_5xx", "read_transport",
                                                            "preparation_budget", "guild_busy")]
        cases.append((ClientError({"Error": {"Code": "ThrottlingException", "Message": SECRET_URL},
                                   "ResponseMetadata": {"RequestId": REQUEST}}, "UpdateItem"), "aws_throttled"))
        for error, expected in cases:
            with self.subTest(reason=expected):
                fixture = usecases.CommandWorkerUseCaseTests()
                fixture.setUp()
                fixture.operation.side_effect = error
                with self.assertLogs(level="INFO") as captured, self.assertRaises(type(error)):
                    fixture.execute()
                retry = next(r for r in records(captured) if r["event"] == "worker_retry")
                self.assertEqual((retry["job_id"], retry["stage"], retry["reason_code"], retry["retry_scope"]),
                                 (JOB, "business", expected, "business"))
                self.assertEqual(retry["level"], "WARNING")
                self.assertIs(fixture.execution.record.status, Status.RETRY)
                self.assertNotIn(SECRET, str(records(captured)))


class DiscordDiagnosticTests(unittest.TestCase):
    def test_uncertain_result_notification_is_warning_while_uncertain_public_post_is_error(self):
        for notification in (False, True):
            with self.subTest(notification=notification), patch.object(transport, "request", return_value=(503, b'{}')), \
                 self.assertLogs(level="WARNING") as captured, self.assertRaises(UnknownDelivery):
                client = transport.Discord(SECRET)
                if notification:
                    client.reply(job(job_id=JOB), {"content": SECRET})
                else:
                    client.post(job(job_id=JOB), {"content": SECRET})
            self.assertEqual(records(captured)[0]["level"], "WARNING" if notification else "ERROR")

    def test_response_failures_have_safe_operation_timing_and_rate_limit_information(self):
        cases = [(429, b'{"retry_after":2.5,"code":20028}', Retryable, "discord_rate_limit"),
                 (503, b'{}', UnknownDelivery, "discord_write_5xx"),
                 (200, b'[1]', UnknownDelivery, "invalid_write_response"),
                 (200, SECRET.encode(), UnknownDelivery, "invalid_write_response"),
                 (413, b'{}', fixtures.TooLarge, "discord_upload_limit")]
        for status, body, error, expected in cases:
            with self.subTest(status=status, body=body), log_context(inherit=False, job_id=JOB), \
                 patch.object(transport, "request", return_value=(status, body)), self.assertLogs(level="WARNING") as captured:
                with self.assertRaises(error):
                    transport.Discord(SECRET).post(job(job_id=JOB), {"content": SECRET_URL})
            record = records(captured)[0]
            self.assertEqual((record["job_id"], record["operation"], record["http_status"], record["reason_code"]),
                             (JOB, "public_post", status, expected))
            self.assertGreaterEqual(record["duration_ms"], 0)
            if status == 429:
                self.assertEqual(record["retry_after_seconds"], 2.5)
            self.assertNotIn(SECRET, str(records(captured)))

    def test_network_and_read_failures_are_logged_without_secret_paths(self):
        for writing in (False, True):
            with self.subTest(writing=writing), log_context(inherit=False, job_id=JOB), \
                 patch.object(transport, "HTTPSConnection", side_effect=OSError(SECRET_URL)), \
                 self.assertLogs(level="WARNING") as captured:
                # Constructor failure is still a failure of the selected Discord operation.
                with self.assertRaises(OSError):
                    if writing:
                        transport.Discord(SECRET).reply(job(job_id=JOB, token=SECRET), {"content": SECRET})
                    else:
                        transport.Discord(SECRET).message(CHANNEL, SENT)
            record = records(captured)[0]
            self.assertEqual(record["operation"], "result_notification" if writing else "source_message_fetch")
            self.assertEqual(record["reason_code"], "discord_transport" if writing else "read_transport")
            self.assertNotIn(SECRET, str(records(captured)))

    def test_get_5xx_and_stream_transport_failures_have_distinct_codes(self):
        with patch.object(transport, "request", return_value=(503, b'{}')), self.assertLogs(level="WARNING") as captured:
            with self.assertRaises(Retryable):
                transport.Discord(SECRET).message(CHANNEL, SENT)
        self.assertEqual(records(captured)[0]["reason_code"], "discord_read_5xx")
        connection = Mock()
        connection.request.side_effect = OSError(SECRET_URL)
        with patch.object(transport, "HTTPSConnection", return_value=connection), self.assertLogs(level="WARNING") as captured:
            with self.assertRaises(Retryable):
                transport.Discord(SECRET).message(CHANNEL, SENT)
        self.assertEqual(records(captured)[0]["reason_code"], "read_transport")
        self.assertNotIn(SECRET, str(records(captured)))

    def test_secret_bearing_error_metadata_cannot_be_serialized(self):
        response = {"code": SECRET_URL, "retry_after": SECRET, "errors": {SECRET_URL: {}, "components": {"message": SECRET}}}
        with patch.object(transport, "request", return_value=(429, json.dumps(response).encode())), \
             self.assertLogs(level="WARNING") as captured:
            with self.assertRaises(Retryable):
                transport.Discord(SECRET).reply(job(token=SECRET), {"content": SECRET})
        record = records(captured)[0]
        self.assertNotIn("discord_code", record)
        self.assertNotIn("retry_after_seconds", record)
        self.assertEqual(record["invalid_fields"], ["components"])
        self.assertNotIn(SECRET, str(records(captured)))


class StateDiagnosticTests(unittest.TestCase):
    def fixture(self):
        fixture = fixtures.DeliveryTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        add_work(fixture.store)
        return fixture

    def test_all_unknown_routes_log_cause_and_manual_review_without_resending(self):
        for cause in ("send_unknown", "storage_failure", "expired_sending", "expired_details"):
            with self.subTest(cause=cause):
                fixture = self.fixture()
                value = job(job_id=JOB)
                history = fixture.repositories.gatcha_history
                if cause.startswith("expired"):
                    history.update(value, status=Status.DETAILS_SENDING if cause == "expired_details" else Status.SENDING,
                                   leaseUntil=NOW - 1)
                elif cause == "send_unknown":
                    fixture.discord.post.side_effect = UnknownDelivery(SECRET_URL)
                else:
                    fixture.discord.post.side_effect = RuntimeError(SECRET_URL)
                with self.assertLogs(level="INFO") as captured:
                    process(fixture.service, value)
                    process(fixture.service, value)
                unknowns = [r for r in records(captured) if r.get("business_status") == "UNKNOWN"]
                self.assertTrue(unknowns)
                self.assertTrue(all(r["job_id"] == JOB and r["level"] == "ERROR" and r["manual_review"] and r.get("reason_code") for r in unknowns))
                self.assertEqual(fixture.discord.post.call_count, 0 if cause.startswith("expired") else 1)
                self.assertEqual(fixture.state(JOB), "UNKNOWN")
                self.assertNotIn(SECRET, str(records(captured)))

    def test_skips_and_expiration_are_info_with_business_result(self):
        for case, expected in (("timer_changed", "SKIPPED"), ("guild_not_allowed", "SKIPPED"), ("deadline_exceeded", "EXPIRED")):
            with self.subTest(case=case):
                fixture = self.fixture()
                value = job("auto", job_id="a" * 24, timer_version="v1")
                if case == "guild_not_allowed":
                    fixture.service.delivery.guild_ids = set()
                elif case == "deadline_exceeded":
                    fixture.service.clock = lambda: NOW + 301
                with self.assertLogs(level="INFO") as captured:
                    process(fixture.service, value)
                state = next(r for r in records(captured) if r.get("status") == expected)
                self.assertEqual((state["level"], state["reason_code"]), ("INFO", case))
                fixture.discord.post.assert_not_called()

    def test_notification_retry_and_expiration_preserve_business_outcome(self):
        fixture = self.fixture()
        value = job("channel_add", job_id=JOB, guild=SOURCE)
        fixture.discord.reply.side_effect = UnknownDelivery(SECRET_URL)
        with self.assertLogs(level="INFO") as captured, self.assertRaises(Retryable):
            process(fixture.service, value)
        retry = next(r for r in records(captured) if r["event"] == "notification_retry")
        self.assertEqual((retry["level"], retry["retry_scope"], retry["business_status"], retry["reason_code"]),
                         ("WARNING", "notification", "SUCCESS", "notification_result_unknown"))
        fixture.service.notifier.clock = lambda: NOW + 891
        with self.assertLogs(level="INFO") as captured:
            process(fixture.service, value)
        abandoned = next(r for r in records(captured) if r["event"] == "notification_abandoned")
        self.assertEqual((abandoned["level"], abandoned["business_status"], abandoned["reason_code"]),
                         ("WARNING", "SUCCESS", "notification_expired"))
        fixture.discord.reply.assert_called_once()
        fixture.discord.channel.assert_called_once()
        self.assertEqual(fixture.state(JOB), "SUCCESS")
        self.assertNotIn(SECRET, str(records(captured)))

    def test_notification_expiration_logs_all_completion_outcomes(self):
        for status in (Status.SUCCESS, Status.FAILED, Status.EXPIRED):
            execution, responder = Mock(), Mock()
            execution.read.return_value = SimpleNamespace(notification_text=SECRET, completion_status=status)
            with self.subTest(status=status), self.assertLogs(level="WARNING") as captured:
                ResultNotifier(responder, clock=lambda: NOW + 891).send(job(job_id=JOB), execution)
            self.assertEqual(records(captured)[0]["business_status"], status.value)
            responder.reply.assert_not_called()
            self.assertNotIn(SECRET, str(records(captured)))


class SchedulerDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.stamp = datetime(2026, 12, 7, tzinfo=timezone.utc)
        self.timer = Timer(guild_id=SOURCE, active=True, version="v1", channel_id=CHANNEL,
                           source_guild_id=SOURCE, slots=(ScheduleSlot(day=0, hour=9),))
        self.queue, self.timers = Mock(), Mock()
        self.timers.list_active.return_value = [self.timer]
        self.service = GatchaSchedulerUseCase(timers=self.timers, queue=self.queue,
            guild_ids=frozenset({SOURCE, DEST}), clock=lambda: self.stamp.timestamp())

    def test_outside_window_and_no_targets_are_distinct(self):
        for outside in (False, True):
            self.timers.list_active.return_value = []
            self.service.clock = lambda: self.stamp.timestamp() + (301 if outside else 0)
            with self.subTest(outside=outside), self.assertLogs(level="INFO") as captured:
                self.service.execute(GatchaSchedulerInput(self.stamp))
            completed = next(r for r in records(captured) if r["event"] == "scheduler_completed")
            self.assertEqual(completed["reason_code"], "outside_window" if outside else "no_targets")
            self.assertEqual(completed["queued_count"], 0)

    def test_partial_enqueue_failure_logs_failed_job_destination_time_and_completed_count(self):
        self.timers.list_active.return_value.append(replace(self.timer, guild_id=DEST))
        self.queue.enqueue.side_effect = [None, ClientError({"Error": {"Code": "AccessDenied", "Message": SECRET_URL}}, "SendMessage")]
        with self.assertLogs(level="INFO") as captured, self.assertRaises(ClientError):
            self.service.execute(GatchaSchedulerInput(self.stamp))
        failure = next(r for r in records(captured) if r["event"] == "scheduler_enqueue_failed")
        failed_job = self.queue.enqueue.call_args.args[0]
        self.assertEqual((failure["job_id"], failure["guild_id"], failure["channel_id"], failure["stage"], failure["queued_count"]),
                         (failed_job["id"], DEST, CHANNEL, "enqueue", 1))
        self.assertEqual(failure["scheduled_at"], int(self.stamp.timestamp()))
        self.assertEqual((failure["aws_service"], failure["aws_operation"], failure["aws_error_code"]),
                         ("sqs", "SendMessage", "AccessDenied"))
        self.assertNotIn(SECRET, str(records(captured)))

    def test_invalid_event_and_initialization_failures_are_safe_and_remain_retryable(self):
        for init in (False, True):
            with self.subTest(initialization=init), \
                 patch.object(runtime, "settings", side_effect=RuntimeError(SECRET_URL) if init else None), \
                 patch.object(runtime, "aws", return_value=(None, None, None)), self.assertLogs(level="ERROR") as captured:
                with self.assertRaisesRegex(RuntimeError, "^scheduler_invocation_failed$") as caught:
                    scheduler.lambda_handler({"scheduled_time": SECRET_URL}, SimpleNamespace(aws_request_id=REQUEST))
            record = records(captured)[0]
            self.assertEqual(record["stage"], "initialization" if init else "schedule_validation")
            self.assertNotIn(SECRET, str(records(captured)) + str(caught.exception))


class LogSafetyTests(unittest.TestCase):
    def test_context_is_restored_after_nested_failures_and_new_requests_start_clean(self):
        before = context_fields()
        with self.assertRaises(RuntimeError):
            with log_context(inherit=False, job_id=JOB):
                raise RuntimeError(SECRET)
        self.assertEqual(context_fields(), before)
        with log_context(job_id=JOB, request_id=REQUEST), self.assertLogs(interactions.LOGGER, "INFO") as captured:
            interactions.lambda_handler(event_for({"type": 1}), None)
        self.assertNotIn("job_id", records(captured)[0])
        self.assertNotIn("request_id", records(captured)[0])

    def test_unapproved_exception_and_provider_values_are_dropped(self):
        error = ClientError({"Error": {"Code": SECRET_URL, "Message": SECRET},
                             "ResponseMetadata": {"RequestId": SECRET_URL}}, "GetParameter")
        log = logger("test.diagnostics")
        with self.assertLogs(log, "ERROR") as captured:
            try:
                raise error
            except ClientError as failure:
                emit(log, logging.ERROR, "test_failure", error=failure, reason_code=SECRET,
                     token=SECRET, content=SECRET_URL, duration_ms=float("nan"))
        record = records(captured)[0]
        self.assertEqual(record["aws_error_code"], "Other")
        self.assertNotIn("reason_code", record)
        self.assertNotIn("duration_ms", record)
        self.assertNotIn("aws_request_id", record)
        self.assertTrue(all(set(frame) == {"file", "line", "function"} for frame in record["stack"]))
        self.assertNotIn(SECRET, str(records(captured)))


if __name__ == "__main__":
    unittest.main()
