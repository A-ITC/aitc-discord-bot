"""Shared fixtures for interactions tests."""

import base64
import json
import os
import time
import unittest
from unittest.mock import Mock, patch
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from adapters import aws_runtime as runtime
from adapters.outbound.dynamodb import GatchaRepositories
from tests.support.fake_dynamodb import MemoryTable


KEY = Ed25519PrivateKey.generate()


APP_ID = "111111111111111111"


GUILD_ID = "222222222222222222"


TEST_ENV = {
    "DISCORD_APPLICATION_ID": APP_ID,
    "DISCORD_PUBLIC_KEY": KEY.public_key().public_bytes_raw().hex(),
    "ALLOWED_GUILD_IDS": GUILD_ID,
}


with patch.dict(os.environ, TEST_ENV):
    import adapters.inbound.command_intake_handler as interactions


interactions.LOGGER.propagate = True


COMMAND = {
    "type": 2,
    "id": "333333333333333333",
    "application_id": APP_ID,
    "token": "test-token",
    "guild_id": GUILD_ID,
    "channel_id": "444444444444444444",
    "member": {},
    "data": {"type": 1, "name": "ping"},
}


def event_for(payload, *, key=KEY, timestamp=None, encoded=False):
    body = (
        payload
        if isinstance(payload, bytes)
        else json.dumps(payload, ensure_ascii=False).encode()
    )
    timestamp = str(int(time.time())) if timestamp is None else str(timestamp)
    signature = key.sign(timestamp.encode() + body).hex()
    return {
        "version": "2.0",
        "rawPath": "/interactions",
        "requestContext": {"http": {"method": "POST"}},
        "headers": {
            "x-signature-ed25519": signature,
            "x-signature-timestamp": timestamp,
        },
        "body": base64.b64encode(body).decode() if encoded else body.decode(),
        "isBase64Encoded": encoded,
    }


class HandlerFixture(unittest.TestCase):
    def setUp(self):
        self.table = MemoryTable()
        self.repositories = GatchaRepositories(table=self.table)
        aws = patch.object(
            runtime, "aws", return_value=(self.repositories, Mock(), None)
        )
        aws.start()
        self.addCleanup(aws.stop)
        callback = patch(
            "adapters.outbound.discord.transport.Discord.acknowledge", return_value=True
        )
        self.callback = callback.start()
        self.addCleanup(callback.stop)
        reply = patch(
            "adapters.outbound.discord.transport.Discord.reply", return_value={}
        )
        reply.start()
        self.addCleanup(reply.stop)
        queue_env = patch.dict(
            os.environ, GATCHA_QUEUE_URL="test-queue", ALLOWED_GUILD_IDS=GUILD_ID
        )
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
