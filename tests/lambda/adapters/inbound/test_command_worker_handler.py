"""Tests for lambda/adapters/inbound/command_worker_handler.py."""

import json
import os
import logging
import unittest
import tests.support.gatcha as fixtures
import subprocess
import sys
from tempfile import TemporaryDirectory
from functools import partial
from unittest.mock import Mock, patch
from tests.support.worker_helpers import process
from composition import execution_service, build_service
from adapters import aws_runtime as runtime
from tests.support.gatcha import interaction, SOURCE, NOW, add_work, job, APP, DEST
from tests.support.command_strategies import CommandStrategyFixture
from adapters.config import Config
from adapters.inbound import command_worker_handler
from adapters.inbound.discord.command_input import prepare
from adapters.outbound.discord import transport
from adapters.outbound.dynamodb import GatchaRepositories
from botocore.exceptions import ClientError
from domain.errors import Retryable
from tests.support.fake_dynamodb import MemoryTable
from tests.support.interactions import interactions, event_for, TEST_ENV
from tests.support.diagnostics import JOB, sqs_record
from tests.support.paths import ROOT
from tests.support.zako import create_images
from adapters.outbound.discord.presenters.zako_result import prepare_zako_reply


class CommandStrategyTests(CommandStrategyFixture):
    def test_zako_worker_uses_no_bot_token_gatcha_settings_or_member_mapping(self):
        request = interaction(name="zako", roles=[])
        session = Mock()
        with (
            TemporaryDirectory() as directory,
            patch.object(
                runtime, "settings", side_effect=AssertionError("gatcha settings")
            ),
            patch.object(
                runtime,
                "member_mappings",
                side_effect=AssertionError("member mappings"),
            ),
            patch("adapters.outbound.discord.transport.Discord.reply") as reply,
            patch.dict(os.environ, {}, clear=True),
        ):
            service = execution_service(
                self.repositories, session, {SOURCE}, clock=lambda: NOW
            )
            service.notifier.renderers["zako"] = partial(
                prepare_zako_reply, image_root=create_images(directory)
            )
            process(service, self.message(request))
            process(service, self.message(request))
        session.client.assert_not_called()
        reply.assert_called_once()
        self.assertEqual(reply.call_args.args[1]["flags"], 32768)
        self.assertEqual(len(reply.call_args.kwargs["files"]), 1)

    def test_ping_worker_uses_no_bot_token_gatcha_settings_or_member_mapping(self):
        request = interaction(name="ping", roles=[])
        session = Mock()
        with (
            patch.object(
                runtime, "settings", side_effect=AssertionError("gatcha settings")
            ),
            patch.object(
                runtime,
                "member_mappings",
                side_effect=AssertionError("member mappings"),
            ),
            patch("adapters.outbound.discord.transport.Discord.reply") as reply,
            patch.dict(os.environ, {}, clear=True),
        ):
            service = execution_service(
                self.repositories, session, {SOURCE}, clock=lambda: NOW
            )
            process(service, self.message(request))
            process(service, self.message(request))
        session.client.assert_not_called()
        reply.assert_called_once()
        self.assertEqual(reply.call_args.args[1]["content"], "Pong!")
        self.assertEqual(
            len(
                [
                    pk
                    for pk, _ in self.fixture.store.items
                    if pk.startswith("SLASH_COMMANDS_HISTORY|")
                ]
            ),
            1,
        )

    def test_current_messages_run_and_malformed_records_are_isolated(self):
        add_work(self.fixture.store)
        old = job()
        automatic = job("auto", timer_version="v1", job_id="automatic")
        self.fixture.timer()
        draw = self.message(interaction(options=[{"type": 1, "name": "draw"}]))
        messages = [
            old,
            self.message(interaction(name="ping")),
            automatic,
            {"kind": "other"},
            draw,
        ]
        records = [
            {
                "messageId": str(index),
                "eventSource": "aws:sqs",
                "body": json.dumps(value),
            }
            for index, value in enumerate(messages)
        ]
        with (
            patch.object(runtime, "aws", return_value=(self.repositories, None, None)),
            patch("composition.execution_service", return_value=self.service),
            patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE),
        ):
            self.assertEqual(
                command_worker_handler.lambda_handler({"Records": records}, None),
                {
                    "batchItemFailures": [
                        {"itemIdentifier": "0"},
                        {"itemIdentifier": "3"},
                    ]
                },
            )
        self.assertEqual(self.discord.post.call_count, 1)

    def test_worker_rejects_missing_array_and_duplicate_dictionary_options_before_execution(
        self,
    ):
        message = self.message(interaction(name="ping"))
        missing = {**message, "data": {"type": 1, "name": "ping"}}
        invalid_options = [[], [{"name": "guild", "value": SOURCE}], None]
        bodies = [json.dumps(missing)] + [
            json.dumps({**message, "data": {**message["data"], "options": options}})
            for options in invalid_options
        ]
        valid = json.dumps(message)
        bodies += [
            valid.replace(
                '"options": {}', '"options": {"guild": "first", "guild": "second"}'
            ),
            valid.replace('"options": {}', '"options": {"hour": NaN}'),
            valid,
        ]
        records = [
            {"messageId": str(index), "eventSource": "aws:sqs", "body": body}
            for index, body in enumerate(bodies)
        ]
        service = Mock()
        with (
            patch.object(runtime, "aws", return_value=(self.repositories, None, None)),
            patch("composition.execution_service", return_value=service),
            patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE),
        ):
            self.assertEqual(
                command_worker_handler.lambda_handler({"Records": records}, None),
                {
                    "batchItemFailures": [
                        {"itemIdentifier": str(index)}
                        for index in range(len(bodies) - 1)
                    ]
                },
            )
        service.execute.assert_called_once()
        self.assertEqual(service.execute.call_args.args[0].command.options, {})


class LoggingBoundaryTests(unittest.TestCase):
    def test_normal_flow_logs_redacted_input_and_completions_without_automatic_context(
        self,
    ):
        repositories, queue = GatchaRepositories(table=MemoryTable()), Mock()
        service = build_service(
            repositories,
            transport.Discord("test-token"),
            Mock(),
            SOURCE,
            {SOURCE},
            "https://example.com",
            clock=lambda: NOW,
        )
        with (
            patch.object(runtime, "aws", return_value=(repositories, queue, None)),
            patch("composition.execution_service", return_value=service),
            patch("adapters.inbound.discord.command_input.time.time", return_value=NOW),
            patch.dict(os.environ, GATCHA_QUEUE_URL="queue", ALLOWED_GUILD_IDS=SOURCE),
            patch.object(transport, "request", side_effect=[(204, b""), (200, b"{}")]),
            self.assertLogs(level="INFO") as captured,
        ):
            self.assertEqual(
                interactions.lambda_handler(event_for(interaction(name="ping")), None)[
                    "statusCode"
                ],
                202,
            )
            body = json.dumps(
                prepare(
                    interaction(name="ping"),
                    Config(APP, b"", frozenset({SOURCE})),
                    now=NOW,
                )
            )
            queue.send_message.assert_not_called()
            self.assertEqual(
                command_worker_handler.lambda_handler(
                    {"Records": [sqs_record(body)]}, None
                ),
                {"batchItemFailures": []},
            )
        self.assertEqual(
            [r.getMessage() for r in captured.records],
            [
                "Result notification completed",
                "Interaction request completed",
                "SQS message execution started",
                "Command batch processing completed",
            ],
        )
        for record in captured.records:
            self.assertEqual(record.levelname, "INFO")
            self.assertTrue(
                {"job_id", "message_id", "request_id", "stage"}.isdisjoint(vars(record))
            )
        self.assertEqual(captured.records[-1].processed_count, 1)
        self.assertEqual(captured.records[-1].failed_count, 0)
        input_record = captured.records[2]
        self.assertEqual(input_record.sqs_message_id, "sqs-record")
        expected = json.loads(body)
        expected["token"] = "[REDACTED]"
        self.assertEqual(input_record.sqs_body, expected)
        self.assertNotIn(
            "test-token", repr([vars(record) for record in captured.records])
        )

    def test_malformed_record_is_isolated_and_exception_trace_is_logged(self):
        message = prepare(
            interaction(name="ping"), Config(APP, b"", frozenset({SOURCE})), now=NOW
        )
        service = Mock()
        batch = [sqs_record(json.dumps(message)), sqs_record("{", "invalid-record")]
        with (
            patch.object(runtime, "aws", return_value=(None, None, None)),
            patch("composition.execution_service", return_value=service),
            patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE),
            self.assertLogs(level="INFO") as captured,
        ):
            self.assertEqual(
                command_worker_handler.lambda_handler({"Records": batch}, None),
                {"batchItemFailures": [{"itemIdentifier": "invalid-record"}]},
            )
        (failure,) = [
            r
            for r in captured.records
            if r.getMessage() == "Command record processing failed"
        ]
        self.assertEqual(failure.getMessage(), "Command record processing failed")
        self.assertIs(failure.exc_info[0], json.JSONDecodeError)
        self.assertIn("Traceback", logging.Formatter().format(failure))
        service.execute.assert_called_once()

    def test_execution_log_preserves_payload_and_masks_repeated_tokens_on_each_retry(
        self,
    ):
        message = prepare(
            interaction(name="ping"), Config(APP, b"", frozenset({SOURCE})), now=NOW
        )
        secret = "synthetic-interaction-token"
        message["token"] = secret
        message["data"]["options"] = {"example": f"prefix-{secret}-suffix"}
        service = Mock()
        service.execute.side_effect = Retryable("preparation_budget")
        event = {"Records": [sqs_record(json.dumps(message))]}
        with (
            patch.object(runtime, "aws", return_value=(None, None, None)),
            patch("composition.execution_service", return_value=service),
            patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE),
            self.assertLogs(level="INFO") as captured,
        ):
            for _ in range(2):
                self.assertEqual(
                    command_worker_handler.lambda_handler(event, None),
                    {"batchItemFailures": [{"itemIdentifier": "sqs-record"}]},
                )
        started = [
            r
            for r in captured.records
            if r.getMessage() == "SQS message execution started"
        ]
        self.assertEqual(len(started), 2)
        for record in started:
            self.assertEqual(record.levelname, "INFO")
            self.assertEqual(record.sqs_body["token"], "[REDACTED]")
            self.assertEqual(
                record.sqs_body["data"]["options"]["example"],
                "prefix-[REDACTED]-suffix",
            )
        self.assertNotIn(secret, repr([vars(record) for record in captured.records]))
        request = service.execute.call_args.args[0]
        self.assertEqual(request.job, message)
        request.job["data"]["options"]["example"] = "changed after logging"
        self.assertEqual(
            started[-1].sqs_body["data"]["options"]["example"],
            "prefix-[REDACTED]-suffix",
        )

    def test_scheduled_execution_logs_full_validated_body_before_running(self):
        message = job("auto", job_id=JOB, timer_version="v1")
        service = Mock()

        def execute(request):
            self.assertEqual(
                captured.records[0].getMessage(), "SQS message execution started"
            )
            self.assertEqual(request.job, message)

        service.execute.side_effect = execute
        with (
            patch.object(runtime, "aws", return_value=(None, None, None)),
            patch("composition.execution_service", return_value=service),
            patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE),
            self.assertLogs(level="INFO") as captured,
        ):
            self.assertEqual(
                command_worker_handler.lambda_handler(
                    {"Records": [sqs_record(json.dumps(message))]}, None
                ),
                {"batchItemFailures": []},
            )
        self.assertEqual(captured.records[0].sqs_body, message)
        self.assertNotIn("token", captured.records[0].sqs_body)

    def test_invalid_body_is_not_dumped_to_info_logs(self):
        message = prepare(
            interaction(name="ping"), Config(APP, b"", frozenset({SOURCE})), now=NOW
        )
        secret = "synthetic-invalid-field-secret"
        message["unexpected"] = secret
        service = Mock()
        with (
            patch.object(runtime, "aws", return_value=(None, None, None)),
            patch("composition.execution_service", return_value=service),
            patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE),
            self.assertLogs(level="INFO") as captured,
        ):
            self.assertEqual(
                command_worker_handler.lambda_handler(
                    {"Records": [sqs_record(json.dumps(message))]}, None
                ),
                {"batchItemFailures": [{"itemIdentifier": "sqs-record"}]},
            )
        service.execute.assert_not_called()
        self.assertFalse(
            any(hasattr(record, "sqs_body") for record in captured.records)
        )
        self.assertNotIn(secret, repr([vars(record) for record in captured.records]))

    def test_initialization_error_is_logged_and_original_exception_is_reraised(self):
        error = ClientError(
            {
                "Error": {
                    "Code": "AccessDeniedException",
                    "Message": "example provider failure",
                }
            },
            "Query",
        )
        with (
            patch.object(runtime, "aws", side_effect=error),
            self.assertLogs(level="ERROR") as captured,
        ):
            with self.assertRaises(ClientError) as caught:
                command_worker_handler.lambda_handler({"Records": []}, None)
        self.assertIs(caught.exception, error)
        self.assertEqual(
            captured.records[0].getMessage(), "Command worker initialization failed"
        )
        self.assertIn("AccessDeniedException", captured.output[0])
        self.assertIn("example provider failure", captured.output[0])
        self.assertIn("Traceback", captured.output[0])

    def test_retryable_error_is_warning_with_original_message_and_trace(self):
        message = prepare(
            interaction(name="ping"), Config(APP, b"", frozenset({SOURCE})), now=NOW
        )
        for reason in (
            "discord_rate_limit",
            "discord_read_5xx",
            "preparation_budget",
            "guild_busy",
        ):
            service = Mock()
            service.execute.side_effect = Retryable(reason)
            with (
                self.subTest(reason=reason),
                patch.object(runtime, "aws", return_value=(None, None, None)),
                patch("composition.execution_service", return_value=service),
                patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE),
                self.assertLogs(level="WARNING") as captured,
            ):
                self.assertEqual(
                    command_worker_handler.lambda_handler(
                        {"Records": [sqs_record(json.dumps(message))]}, None
                    ),
                    {"batchItemFailures": [{"itemIdentifier": "sqs-record"}]},
                )
            self.assertEqual(captured.records[0].levelname, "WARNING")
            self.assertIn("Retryable: " + reason, captured.output[0])
            self.assertIsNotNone(captured.records[0].exc_info[2])

    def test_invalid_sqs_event_is_logged_before_initialization(self):
        with (
            patch.object(runtime, "aws") as aws,
            self.assertLogs(level="ERROR") as captured,
        ):
            with self.assertRaisesRegex(RuntimeError, "worker_invalid_event"):
                command_worker_handler.lambda_handler({"Records": "invalid"}, None)
        self.assertEqual(captured.records[0].getMessage(), "Invalid SQS event")
        aws.assert_not_called()


class DiscordLoggingTests(unittest.TestCase):
    def test_credentials_in_exception_chains_and_notes_are_safe_in_worker_logs(self):
        bot_secret, interaction_secret = (
            "synthetic-bot-token",
            "synthetic-interaction-token",
        )
        cause = ValueError(
            f"Invalid header value {repr(('Bot ' + bot_secret).encode())}"
        )
        cause.add_note(interaction_secret)
        failure = OSError(f"/webhooks/{APP}/{interaction_secret}/messages/@original")
        failure.__cause__ = cause
        failure.add_note(bot_secret)
        connection = Mock()
        connection.request.side_effect = failure
        fixture = fixtures.DeliveryFixture()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        service = build_service(
            fixture.repositories,
            transport.Discord(bot_secret),
            fixture.lookup,
            SOURCE,
            {SOURCE, DEST},
            "https://example.com",
            clock=lambda: NOW,
        )
        message = prepare(
            interaction(name="ping"), Config(APP, b"", frozenset({SOURCE})), now=NOW
        )
        message["token"] = interaction_secret
        with (
            patch.object(transport, "HTTPSConnection", return_value=connection),
            patch.object(runtime, "aws", return_value=(None, None, None)),
            patch("composition.execution_service", return_value=service),
            patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE),
            self.assertLogs(level="WARNING") as captured,
        ):
            self.assertEqual(
                command_worker_handler.lambda_handler(
                    {"Records": [sqs_record(json.dumps(message))]}, None
                ),
                {"batchItemFailures": [{"itemIdentifier": "sqs-record"}]},
            )
        formatted = "\n".join(captured.output)
        # Check structured exception data as well as the human-readable output.
        structured = repr([vars(record) for record in captured.records])
        for secret in (
            bot_secret,
            interaction_secret,
            f"/webhooks/{APP}/",
            "Invalid header value",
        ):
            self.assertNotIn(secret, formatted + structured)
        self.assertIn("discord_request_failed (OSError)", formatted)
        self.assertIn("discord_request_value_error", formatted)
        self.assertIn("connection.request", formatted)
        self.assertTrue(
            any(
                r.getMessage() == "Command processing will be retried"
                for r in captured.records
            )
        )


class HandlerImportTests(unittest.TestCase):
    def test_import_has_no_network_calls(self):
        module = "adapters.inbound.command_worker_handler"
        code = (
            "import socket, importlib, sys; "
            "socket.socket=lambda *a,**k:(_ for _ in ()).throw(AssertionError('network')); "
            f"handler=importlib.import_module({module!r}); "
            "assert callable(handler.lambda_handler); "
            "assert 'boto3' not in sys.modules; assert 'botocore' not in sys.modules"
        )
        env = {
            name: value for name, value in os.environ.items() if name not in TEST_ENV
        }
        if module == "adapters.inbound.command_intake_handler":
            env.update(TEST_ENV)
        else:
            code += "; assert 'adapters.inbound.command_intake_handler' not in sys.modules; assert 'cryptography' not in sys.modules"
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            env=env | {"PYTHONPATH": str(ROOT / "lambda")},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
