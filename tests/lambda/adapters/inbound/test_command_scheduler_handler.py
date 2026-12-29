"""定時コマンドのLambdaハンドラーの入力と依存解決を検証する。"""

from unittest.mock import patch, Mock
from adapters import aws_runtime as runtime
from adapters.inbound import command_scheduler_handler
from domain.errors import InvalidCommand
from tests.support.diagnostics import RecoveryLoggingFixture
from datetime import datetime, timezone
import json
import os
import unittest
import subprocess
import sys
from adapters.outbound.dynamodb import GatchaRepositories
from tests.support.fake_dynamodb import MemoryTable
from tests.support.gatcha import SOURCE, DEST, CHANNEL
from tests.support.interactions import TEST_ENV
from tests.support.paths import ROOT


class RecoveryLoggingTests(RecoveryLoggingFixture):
    def test_scheduler_initialization_error_keeps_original_exception(self):
        error = RuntimeError("example scheduler initialization failure")
        with (
            patch.object(runtime, "settings", side_effect=error),
            self.assertLogs(level="ERROR") as captured,
        ):
            with self.assertRaises(RuntimeError) as caught:
                command_scheduler_handler.lambda_handler({}, None)
        self.assertIs(caught.exception, error)
        self.assertIn("example scheduler initialization failure", captured.output[0])


class GatchaProtocolTests(unittest.TestCase):
    def test_scheduler_rejects_non_hourly_event_before_aws_initialization(self):
        """正時以外のイベントはAWS依存を初期化せずに拒否する。"""
        event = {
            "scheduled_time": "2026-11-22T15:01:00Z",
        }
        with (
            patch.object(runtime, "settings"),
            patch.object(runtime, "aws") as aws,
            patch.dict(os.environ, ALLOWED_GUILD_IDS=DEST),
            self.assertLogs(level="ERROR"),
        ):
            with self.assertRaisesRegex(
                InvalidCommand, "Expected an hourly scheduled_time"
            ):
                command_scheduler_handler.lambda_handler(event, None)
        aws.assert_not_called()

    def test_scheduler_uses_jst_and_deterministic_job_ids(self):
        stamp = datetime(2026, 11, 22, 15, tzinfo=timezone.utc)
        store, queue = MemoryTable(), Mock()
        repositories = GatchaRepositories(table=store)
        store.put(
            "TIMERS",
            f"GUILD#{DEST}",
            guild_id=DEST,
            channel_id=CHANNEL,
            source_guild_id=SOURCE,
            slots=[{"day": 0, "hour": 0}],
            version="v1",
        )
        store.put(
            "TIMERS",
            f"GUILD#{SOURCE}",
            guild_id=SOURCE,
            active=False,
            version="stopped",
        )
        with (
            patch.object(
                runtime, "settings", return_value=(SOURCE, "https://a-i-t-c.com")
            ),
            patch.object(runtime, "aws", return_value=(repositories, queue, None)),
            patch.object(
                command_scheduler_handler.time,
                "time",
                return_value=stamp.timestamp() + 30,
            ),
            patch.dict(
                os.environ,
                ALLOWED_GUILD_IDS=f"{SOURCE},{DEST}",
                GATCHA_QUEUE_URL="queue",
            ),
        ):
            for _ in range(2):
                self.assertEqual(
                    command_scheduler_handler.lambda_handler(
                        {"scheduled_time": stamp.isoformat()}, None
                    )["queued"],
                    1,
                )
        jobs = [
            json.loads(call.kwargs["MessageBody"])
            for call in queue.send_message.call_args_list
        ]
        self.assertEqual(jobs[0]["id"], jobs[1]["id"])
        self.assertEqual(jobs[0]["deadline"], int(stamp.timestamp()) + 300)
        self.assertEqual(jobs[0]["source_guild_id"], SOURCE)
        self.assertEqual(jobs[0]["timestamp"], int(stamp.timestamp()) * 1000)


class HandlerImportTests(unittest.TestCase):
    def test_import_has_no_network_calls(self):
        module = "adapters.inbound.command_scheduler_handler"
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
