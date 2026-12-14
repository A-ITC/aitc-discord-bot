import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lambda"))
KEY = Ed25519PrivateKey.generate()
APP_ID = "111111111111111111"
GUILD_ID = "222222222222222222"
TEST_ENV = {"DISCORD_APPLICATION_ID": APP_ID, "DISCORD_PUBLIC_KEY": KEY.public_key().public_bytes_raw().hex(),
            "ALLOWED_GUILD_IDS": GUILD_ID}
with patch.dict(os.environ, TEST_ENV):
    import adapters.inbound.command_intake_handler as interactions
from adapters.config import Config
from adapters.inbound.http.responses import RequestError
from adapters.inbound.discord.verification import verify_request
from adapters import aws_runtime as runtime
from adapters.outbound.dynamodb import GatchaRepositories
from fake_dynamodb import MemoryTable

interactions.LOGGER.propagate = True
COMMAND = {"type": 2, "id": "333333333333333333", "application_id": APP_ID,
           "token": "test-token", "guild_id": GUILD_ID, "channel_id": "444444444444444444", "member": {},
           "data": {"type": 1, "name": "ping"}}


def event_for(payload, *, key=KEY, timestamp=None, encoded=False):
    body = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode()
    timestamp = str(int(time.time())) if timestamp is None else str(timestamp)
    signature = key.sign(timestamp.encode() + body).hex()
    return {"version": "2.0", "rawPath": "/interactions", "requestContext": {"http": {"method": "POST"}},
            "headers": {"x-signature-ed25519": signature, "x-signature-timestamp": timestamp},
            "body": base64.b64encode(body).decode() if encoded else body.decode(), "isBase64Encoded": encoded}


class HandlerTests(unittest.TestCase):
    """HTTP受付ハンドラーの署名検証・入力処理・応答を検証する。
    改ざんや不正な実行先の拒否、初回応答、安全なログを確認する。
    履歴とDiscord応答を差し替え、実際の通信なしで実行する。"""
    def setUp(self):
        self.table = MemoryTable()
        self.repositories = GatchaRepositories(table=self.table)
        aws = patch.object(runtime, 'aws', return_value=(self.repositories, Mock(), None))
        aws.start()
        self.addCleanup(aws.stop)
        callback = patch("adapters.outbound.discord.transport.Discord.acknowledge", return_value=True)
        self.callback = callback.start()
        self.addCleanup(callback.stop)
        queue_env = patch.dict(os.environ, GATCHA_QUEUE_URL='test-queue')
        queue_env.start()
        self.addCleanup(queue_env.stop)

    def invoke(self, event, status):
        result = interactions.lambda_handler(event, None)
        self.assertEqual(result["statusCode"], status, result)
        if status == 202:
            self.assertEqual(result["body"], "")
            return self.callback.call_args.args[1]
        self.assertEqual(result["headers"]["content-type"], "application/json")
        return json.loads(result["body"])

    def test_ping_command_and_no_network(self):
        with patch("socket.socket", side_effect=AssertionError("network call")):
            body = self.invoke(event_for(COMMAND), 202)
        self.assertEqual(body, {"type": 5, "data": {"flags": 64}})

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
        for headers in (None, {}, {"x-signature-ed25519": "ab"}, {"x-signature-timestamp": "123"}):
            event = event_for({"type": 1}); event["headers"] = headers
            self.invoke(event, 401)
        for name in ("x-signature-ed25519", "x-signature-timestamp"):
            for value in (None, "", "xx", "1,2", []):
                with self.subTest(name=name, value=value):
                    event = event_for({"type": 1}); event["headers"][name] = value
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
        event = event_for({"type": 1}, encoded=True); event["body"] = "%%%"
        self.invoke(event, 400)
        event = event_for({"type": 1}); event["body"] = None
        self.invoke(event, 400)
        event = event_for({"type": 1}); event["isBase64Encoded"] = "false"
        self.invoke(event, 400)
        for raw in (b'{', b'[]', b'null', b'{"type":true}', b'{"type":1,"type":2}', b'{"type":NaN}'):
            self.invoke(event_for(raw), 400)
        self.invoke(event_for(b'\xff', encoded=True), 400)

    def test_contexts_rejected(self):
        for changes in ({"guild_id": "444444444444444444"}, {"application_id": "444444444444444444"},
                        {"guild_id": None}, {"member": None}, {"context": 1}, {"guild_id": []}):
            self.invoke(event_for(COMMAND | changes), 403)

    def test_unsupported_interactions_and_commands(self):
        for kind in (0, 3, 4, 5, 99):
            self.invoke(event_for({"type": kind}), 400)
        body = self.invoke(event_for(COMMAND | {"data": {"type": 1, "name": "old"}}), 202)
        self.assertEqual(body["data"]["flags"], 64)
        for data in (None, {}, {"type": True, "name": "ping"}, {"type": 1, "name": "ping", "options": None},
                     {"type": 1, "name": "ping", "options": [{"name": "extra"}]}, {"type": 1, "name": 1}):
            self.invoke(event_for(COMMAND | {"data": data}), 400)
        self.invoke(event_for(COMMAND | {"data": {"type": 1, "name": "ping", "options": []}}), 202)

    def test_http_routing_and_bad_events(self):
        self.invoke(None, 400)
        self.invoke({}, 400)
        event = event_for({"type": 1}); event["requestContext"] = None
        self.invoke(event, 400)
        event = event_for({"type": 1}); event["rawPath"] = "/wrong"
        self.invoke(event, 404)
        event = event_for({"type": 1}); event["requestContext"]["http"]["method"] = "GET"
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


class ConfigurationTests(unittest.TestCase):
    """設定値の検証と、ハンドラーの初期読み込み時の性質を確認する。
    不正なID・公開鍵・許可ギルドを拒否し、重複ギルドの整理を検証する。
    別プロセスでimportし、読み込み時の通信やAWS SDK初期化を検出する。"""
    def test_invalid_config_and_deduplication(self):
        config = Config.from_environment(TEST_ENV | {"ALLOWED_GUILD_IDS": f"{GUILD_ID},{GUILD_ID}"})
        self.assertEqual(config.guild_ids, frozenset([GUILD_ID]))
        for name, value in (("DISCORD_APPLICATION_ID", "123"), ("DISCORD_PUBLIC_KEY", "xx"),
                            ("ALLOWED_GUILD_IDS", ""), ("ALLOWED_GUILD_IDS", f"{GUILD_ID},")):
            with self.subTest(name=name), self.assertRaises(ValueError):
                Config.from_environment(TEST_ENV | {name: value})

    def test_import_has_no_network_calls(self):
        for module in ('adapters.inbound.command_intake_handler', 'adapters.inbound.command_worker_handler', 'adapters.inbound.gatcha_scheduler_handler'):
            with self.subTest(handler=module):
                code = ("import socket, importlib, sys; "
                        "socket.socket=lambda *a,**k:(_ for _ in ()).throw(AssertionError('network')); "
                        f"handler=importlib.import_module({module!r}); "
                        "assert callable(handler.lambda_handler); "
                        "assert 'boto3' not in sys.modules; assert 'botocore' not in sys.modules")
                env = {name: value for name, value in os.environ.items() if name not in TEST_ENV}
                if module == 'adapters.inbound.command_intake_handler':
                    env.update(TEST_ENV)
                else:
                    code += "; assert 'adapters.inbound.command_intake_handler' not in sys.modules; assert 'cryptography' not in sys.modules"
                result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                                        env=env | {"PYTHONPATH": str(ROOT / "lambda")})
                self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
