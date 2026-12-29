"""Tests for lambda/adapters/inbound/command_intake_handler.py."""

import os
import json
import subprocess
import sys
import textwrap
import time
import unittest
from unittest.mock import Mock, patch
from adapters.outbound.dynamodb import GatchaRepositories
from adapters import aws_runtime as runtime
from tests.support.fake_dynamodb import MemoryTable
from tests.support.gatcha import SOURCE, interaction, CommandFixture
from domain.value_objects.history_status import HistoryStatus
from tests.support.interactions import (
    interactions,
    event_for,
    GUILD_ID,
    KEY,
    COMMAND,
    HandlerFixture,
    TEST_ENV,
)
from tests.support.paths import ROOT
from tests.support.gatcha_intake import CHANNEL, CallbackIntakeFixture
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from adapters.inbound.http.responses import RequestError
from adapters.inbound.discord.verification import verify_request


class GatchaCommandTests(CommandFixture):
    def test_signed_http_gatcha_call_never_sends_to_queue(self):
        from tests.support.interactions import interactions, event_for

        queue = Mock()
        request = interaction(options=[{"type": 1, "name": "draw"}])
        request["id"] = str((int(time.time() * 1000) - 1420070400000) << 22)
        with (
            patch.object(
                runtime, "settings", return_value=(SOURCE, "https://a-i-t-c.com")
            ),
            patch.object(
                runtime,
                "aws",
                return_value=(GatchaRepositories(table=MemoryTable()), queue, None),
            ),
            patch(
                "adapters.outbound.discord.transport.request", return_value=(204, b"")
            ) as network,
            patch.dict(
                os.environ,
                GATCHA_QUEUE_URL="queue",
                ALLOWED_GUILD_IDS=SOURCE,
                GATCHA_SOURCE_GUILD_ID=SOURCE,
            ),
        ):
            response = interactions.lambda_handler(event_for(request), None)
        self.assertEqual(response["statusCode"], 202)
        self.assertEqual(response["body"], "")
        self.assertEqual(
            network.call_args_list[0].args[1:3],
            (
                "POST",
                f"/api/v10/interactions/{request['id']}/{request['token']}/callback",
            ),
        )
        self.assertEqual(network.call_args.args[1], "PATCH")
        queue.send_message.assert_not_called()


class CallbackIntakeTests(CallbackIntakeFixture):
    def test_signed_management_call_acknowledges_before_aws_and_finishes_by_editing_original(
        self,
    ):
        response = self.invoke()
        self.assertEqual(
            response, {"statusCode": 202, "body": "", "isBase64Encoded": False}
        )
        self.assertEqual(self.events, ["callback", "aws"])
        payload = json.loads(self.network.call_args.args[4])
        self.assertEqual(payload, {"type": 5})
        self.assertIs(self.record().status, HistoryStatus.SUCCESS)
        discord = self.discord
        self.queue.send_message.assert_not_called()
        self.assertTrue(self.repositories.sources.find_by_id(GUILD_ID, CHANNEL).active)
        self.assertIs(self.record().status, HistoryStatus.SUCCESS)
        discord.reply.assert_called_once()
        self.assertIn("登録元に追加", discord.reply.call_args.args[1]["content"])

    def test_invalid_signature_and_context_make_no_callback_or_aws_calls(self):
        event = event_for(self.request)
        event["body"] += " "
        self.assertEqual(interactions.lambda_handler(event, None)["statusCode"], 401)
        self.assertEqual(
            self.invoke({**self.request, "guild_id": "999999999999999999"})[
                "statusCode"
            ],
            403,
        )
        self.network.assert_not_called()
        self.aws.assert_not_called()

    def test_invalid_management_role_is_rejected_after_acknowledgement(self):
        response = self.invoke({**self.request, "member": {"roles": []}})
        self.assertEqual(response["statusCode"], 202)
        payload = json.loads(self.network.call_args.args[4])
        self.assertEqual(payload, {"type": 5})
        self.assertEqual(self.events, ["callback", "aws"])
        discord = self.discord
        self.queue.send_message.assert_not_called()
        self.assertIn("指定管理者ロール", discord.reply.call_args.args[1]["content"])
        discord.channel.assert_not_called()
        self.assertIsNone(self.repositories.sources.find_by_id(GUILD_ID, CHANNEL))
        self.assertEqual(self.record().result, "invalid_command")
        self.queue.send_message.assert_not_called()

    def test_discord_option_types_are_checked_before_callback_storage_and_queue(self):
        cases = [
            (3, 9),
            (4, "9"),
            (4, True),
            (5, 0),
            (6, 123),
            (7, 123),
            (8, False),
            (9, 123),
            (10, True),
            (11, 123),
        ]
        for option_type, value in cases:
            incoming = {
                **self.request,
                "data": {
                    "type": 1,
                    "name": "future",
                    "options": [
                        {"type": option_type, "name": "argument", "value": value}
                    ],
                },
            }
            with self.subTest(option_type=option_type, value=value):
                self.assertEqual(self.invoke(incoming)["statusCode"], 400)
        self.network.assert_not_called()
        self.aws.assert_not_called()
        self.queue.send_message.assert_not_called()
        self.assertEqual(self.table.items, {})

    def test_ambiguous_hierarchy_and_duplicate_arguments_are_rejected_before_callback(
        self,
    ):
        cases = [
            [{"type": 1, "name": "draw"}, {"type": 1, "name": "remove"}],
            [{"type": 2, "name": "timer"}],
            [
                {
                    "type": 2,
                    "name": "timer",
                    "value": "bad",
                    "options": [{"type": 1, "name": "remove"}],
                }
            ],
            [{"type": 1, "name": "draw", "options": [{"type": 1, "name": "extra"}]}],
            [
                {"type": 3, "name": "guild", "value": GUILD_ID},
                {"type": 3, "name": "guild", "value": GUILD_ID},
            ],
        ]
        for options in cases:
            with self.subTest(options=options):
                self.assertEqual(
                    self.invoke(
                        {
                            **self.request,
                            "data": {"type": 1, "name": "gatcha", "options": options},
                        }
                    )["statusCode"],
                    400,
                )
        self.network.assert_not_called()
        self.aws.assert_not_called()
        self.queue.send_message.assert_not_called()
        self.assertEqual(self.table.items, {})

    def test_invalid_callback_token_is_rejected_before_any_external_io(self):
        self.aws.side_effect = None
        self.aws.return_value = (self.repositories, self.queue, None)
        response = self.invoke({**self.request, "token": "bad/token"})
        self.assertEqual(response["statusCode"], 400)
        self.assertIsNone(self.record())
        self.aws.assert_not_called()
        self.network.assert_not_called()
        self.queue.send_message.assert_not_called()

    def test_callback_failure_does_not_persist_or_execute_a_command(self):
        self.network.return_value = (404, b'{"code":10062}')
        self.network.side_effect = None
        with self.assertLogs(level="INFO") as logs:
            response = self.invoke()
        self.assertEqual(response["statusCode"], 500)
        self.aws.assert_not_called()
        self.queue.send_message.assert_not_called()
        self.assertEqual(self.table.items, {})
        self.assertTrue(
            any(
                getattr(r, "http_status", None) == 404
                and getattr(r, "discord_code", None) == 10062
                for r in logs.records
            )
        )
        self.assertNotIn(self.request["token"], "\n".join(logs.output))

    def test_aws_initialization_failure_edits_placeholder_and_returns_empty_202(self):
        self.aws.side_effect = RuntimeError("private-initialization-details")
        with self.assertLogs(level="INFO") as logs:
            response = self.invoke()
        self.assertEqual(response["statusCode"], 202)
        self.assertEqual(response["body"], "")
        self.assertEqual(self.events, ["callback", "error_reply"])
        self.assertIn(
            "受付処理に失敗", json.loads(self.network.call_args.args[4])["content"]
        )
        self.assertTrue(
            any(
                getattr(r, "exception_type", None) == "RuntimeError"
                for r in logs.records
            )
        )
        self.queue.send_message.assert_not_called()

    def test_history_failure_does_not_enqueue_and_marks_known_failure(self):
        self.enter(
            patch.object(
                self.repositories.slash_commands_history,
                "receive",
                side_effect=RuntimeError("storage"),
            )
        )
        with self.assertLogs(level="INFO") as captured:
            response = self.invoke()
        self.assertEqual(response["statusCode"], 202)
        self.assertIs(self.record().status, HistoryStatus.FAILED)
        self.queue.send_message.assert_not_called()
        self.assertEqual(self.events, ["callback", "aws", "error_reply"])
        failure = next(
            r
            for r in captured.records
            if getattr(r, "intake_status", None) == "receipt_failed"
        )
        self.assertEqual(failure.exception_type, "RuntimeError")

    def test_notification_retry_does_not_repeat_management(self):
        from domain.errors import Retryable

        with patch.object(
            self.repositories.sources, "save", wraps=self.repositories.sources.save
        ) as save:
            self.discord.reply.side_effect = [Retryable("notification"), {}]
            self.assertEqual(self.invoke()["statusCode"], 202)
        save.assert_called_once()
        self.assertIs(self.record().status, HistoryStatus.SUCCESS)
        self.assertEqual(self.discord.reply.call_count, 2)
        self.queue.send_message.assert_not_called()

    def test_ambiguous_storage_failure_leaves_unknown_history_for_review(self):
        with patch.object(
            self.repositories.sources,
            "save",
            side_effect=RuntimeError("storage outcome unknown"),
        ) as save:
            self.assertEqual(self.invoke()["statusCode"], 202)
        save.assert_called_once()
        self.assertIs(self.record().status, HistoryStatus.UNKNOWN)
        self.discord.reply.assert_not_called()

    def test_duplicate_acknowledgement_preserves_completed_command_and_does_not_repeat_management(
        self,
    ):
        self.invoke()
        discord = self.discord
        self.queue.send_message.assert_not_called()
        self.network.side_effect = None
        self.network.return_value = (400, b'{"code":40060}')
        self.assertEqual(self.invoke()["statusCode"], 202)
        self.assertIs(self.record().status, HistoryStatus.SUCCESS)
        discord.reply.assert_called_once()

    def test_error_reply_failure_does_not_send_a_second_initial_response_or_leak_tokens(
        self,
    ):
        self.aws.side_effect = RuntimeError("private-initialization-details")
        self.network.side_effect = [(204, b""), (404, b'{"code":10015}')]
        with self.assertLogs(level="INFO") as logs:
            self.assertEqual(self.invoke()["statusCode"], 202)
        self.assertEqual(self.network.call_count, 2)
        self.assertTrue(
            any(
                r.getMessage() == "Command intake error notification failed"
                for r in logs.records
            )
        )
        self.assertNotIn(self.request["token"], "\n".join(logs.output))

    def test_callback_path_imports_no_aws_sdk_in_a_fresh_process(self):
        code = textwrap.dedent('''
            import json, sys
            from unittest.mock import patch
            from adapters.config import Config
            from composition import interaction_dependencies
            from adapters.inbound.discord.interactions import dispatch
            from adapters import aws_runtime as runtime
            class CallbackReached(Exception):
                """初回応答の通信処理へ到達したことを知らせるテスト用例外。
                別プロセスの受付テストで、Callbackに到達した時点で処理を止める。
                その時点でAWS SDKの初期化や通信が起きていないことを確認する。"""
                pass
            def callback(*args, **kwargs):
                assert 'boto3' not in sys.modules
                assert 'botocore' not in sys.modules
                assert args[1] == 'POST' and args[2].endswith('/callback')
                raise CallbackReached()
            request = json.loads(sys.argv[1])
            config = Config(request['application_id'], b'0' * 32, frozenset([request['guild_id']]))
            with patch.object(runtime, 'settings', return_value=(request['guild_id'], 'https://example.com')), \\
                 patch.object(runtime, 'aws', side_effect=AssertionError('AWS before callback')) as aws, \\
                 patch('adapters.outbound.discord.transport.request', side_effect=callback):
                try: dispatch(request, config, interaction_dependencies())
                except RuntimeError as error:
                    # The transport replaces unexpected provider exceptions before propagating them.
                    assert str(error) == 'discord_request_failed (CallbackReached)'
                else: raise AssertionError('No callback')
                aws.assert_not_called()
        ''')
        result = subprocess.run(
            [sys.executable, "-c", code, json.dumps(self.request)],
            capture_output=True,
            text=True,
            env=dict(os.environ, PYTHONPATH=str(ROOT / "lambda")),
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class HandlerTests(HandlerFixture):
    def test_ping_finishes_in_http_invocation_without_queue_token_or_gatcha_dependencies(
        self,
    ):
        request = COMMAND | {"id": str((int(time.time() * 1000) - 1420070400000) << 22)}
        with (
            patch.object(
                runtime, "settings", side_effect=AssertionError("gatcha settings")
            ),
            patch.object(
                runtime, "member_mappings", side_effect=AssertionError("master table")
            ),
            patch(
                "adapters.outbound.ssm.bot_token_provider.bot_token",
                side_effect=AssertionError("SSM"),
            ),
            patch(
                "adapters.outbound.discord.transport.Discord.reply", return_value={}
            ) as reply,
        ):
            self.invoke(event_for(request), 202)
        reply.assert_called_once()
        self.assertEqual(reply.call_args.args[1]["content"], "Pong!")
        from adapters.inbound.discord.history import history_job

        self.assertIs(
            self.repositories.slash_commands_history.find_by_job(
                history_job(request)
            ).status,
            HistoryStatus.SUCCESS,
        )
        runtime.aws()[1].send_message.assert_not_called()

    def test_lambda_remaining_time_is_passed_to_dependency_composition(self):
        context = Mock()
        context.get_remaining_time_in_millis.return_value = 23000
        with (
            patch.object(
                interactions, "interaction_dependencies", return_value=Mock()
            ) as build,
            patch.object(interactions, "dispatch", return_value=None),
        ):
            self.assertEqual(
                interactions.lambda_handler(event_for(COMMAND), context)["statusCode"],
                202,
            )
        build.assert_called_once_with(
            remaining_millis=context.get_remaining_time_in_millis
        )

    def test_random_reply_commands_acknowledge_publicly_without_arguments_or_member_roles(
        self,
    ):
        for name in ("zako", "homeru"):
            with self.subTest(name=name):
                request = COMMAND | {
                    "member": {"roles": []},
                    "data": {"type": 1, "name": name, "options": []},
                }
                self.assertEqual(self.invoke(event_for(request), 202), {"type": 5})

    def test_ping_command_and_no_network(self):
        with patch("socket.socket", side_effect=AssertionError("network call")):
            body = self.invoke(event_for(COMMAND), 202)
        self.assertEqual(body, {"type": 5})

    def test_discord_ping_needs_no_guild(self):
        self.assertEqual(self.invoke(event_for({"type": 1}), 200), {"type": 1})

    def test_body_bytes_and_header_case(self):
        raw = '{ "type": 1, "note": "日本語" }'.encode()
        for encoded in (False, True):
            with self.subTest(encoded=encoded):
                event = event_for(raw, encoded=encoded)
                event["headers"] = {k.upper(): v for k, v in event["headers"].items()}
                self.invoke(event, 200)

    def test_tampering_and_wrong_key(self):
        event = event_for({"type": 1})
        event["body"] += " "
        self.invoke(event, 401)
        self.invoke(event_for({"type": 1}, key=Ed25519PrivateKey.generate()), 401)

    def test_signature_headers(self):
        for headers in (
            None,
            {},
            {"x-signature-ed25519": "ab"},
            {"x-signature-timestamp": "123"},
        ):
            event = event_for({"type": 1})
            event["headers"] = headers
            self.invoke(event, 401)
        for name in ("x-signature-ed25519", "x-signature-timestamp"):
            for value in (None, "", "xx", "1,2", []):
                with self.subTest(name=name, value=value):
                    event = event_for({"type": 1})
                    event["headers"][name] = value
                    self.invoke(event, 401)
            event = event_for({"type": 1})
            event["headers"][name.upper()] = event["headers"][name]
            self.invoke(event, 401)

    def test_timestamp_boundaries(self):
        now = 1_800_000_000
        for delta in (-301, -300, 0, 300, 301):
            event = event_for({"type": 1}, timestamp=now + delta)
            if abs(delta) <= 300:
                verify_request(event, event["body"].encode(), KEY.public_key(), now)
            else:
                with self.assertRaises(RequestError):
                    verify_request(event, event["body"].encode(), KEY.public_key(), now)

    def test_invalid_body_and_json(self):
        event = event_for({"type": 1}, encoded=True)
        event["body"] = "%%%"
        self.invoke(event, 400)
        event = event_for({"type": 1})
        event["body"] = None
        self.invoke(event, 400)
        event = event_for({"type": 1})
        event["isBase64Encoded"] = "false"
        self.invoke(event, 400)
        for raw in (
            b"{",
            b"[]",
            b"null",
            b'{"type":true}',
            b'{"type":1,"type":2}',
            b'{"type":NaN}',
        ):
            self.invoke(event_for(raw), 400)
        self.invoke(event_for(b"\xff", encoded=True), 400)

    def test_contexts_rejected(self):
        for changes in (
            {"guild_id": "444444444444444444"},
            {"application_id": "444444444444444444"},
            {"guild_id": None},
            {"member": None},
            {"context": 1},
            {"guild_id": []},
        ):
            self.invoke(event_for(COMMAND | changes), 403)

    def test_unsupported_interactions_and_commands(self):
        for kind in (0, 3, 4, 5, 99):
            self.invoke(event_for({"type": kind}), 400)
        body = self.invoke(
            event_for(COMMAND | {"data": {"type": 1, "name": "old"}}), 202
        )
        self.assertEqual(body, {"type": 5})
        for data in (
            None,
            {},
            {"type": True, "name": "ping"},
            {"type": 1, "name": "ping", "options": None},
            {"type": 1, "name": "ping", "options": [{"name": "extra"}]},
            {"type": 1, "name": 1},
        ):
            self.invoke(event_for(COMMAND | {"data": data}), 400)
        self.invoke(
            event_for(COMMAND | {"data": {"type": 1, "name": "ping", "options": []}}),
            202,
        )

    def test_http_routing_and_bad_events(self):
        self.invoke(None, 400)
        self.invoke({}, 400)
        event = event_for({"type": 1})
        event["requestContext"] = None
        self.invoke(event, 400)
        event = event_for({"type": 1})
        event["rawPath"] = "/wrong"
        self.invoke(event, 404)
        event = event_for({"type": 1})
        event["requestContext"]["http"]["method"] = "GET"
        self.invoke(event, 404)

    def test_logs_do_not_dump_requests_but_include_exception_details(self):
        secret = "sensitive-token-and-profile"
        event = event_for(COMMAND | {"token": secret, "user": {"username": secret}})
        with self.assertLogs(interactions.LOGGER, "INFO") as logs:
            self.invoke(event, 202)
        self.assertNotIn(secret, "".join(logs.output))
        with patch.object(interactions, "dispatch", side_effect=RuntimeError(secret)):
            with self.assertLogs(interactions.LOGGER, "INFO") as logs:
                self.invoke(event, 500)
        self.assertIn(secret, "".join(logs.output))
        self.assertIn("RuntimeError", "".join(logs.output))
        self.assertIn("Traceback", "".join(logs.output))
        self.assertIsNotNone(logs.records[0].exc_info)

    def test_cold_start_flag(self):
        interactions._cold_start = True
        with self.assertLogs(interactions.LOGGER, "INFO") as logs:
            self.invoke(event_for({"type": 1}), 200)
            self.invoke(event_for({"type": 1}), 200)
        self.assertTrue(logs.records[0].cold_start)
        self.assertFalse(logs.records[1].cold_start)


class HandlerImportTests(unittest.TestCase):
    def test_import_has_no_network_calls(self):
        module = "adapters.inbound.command_intake_handler"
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
