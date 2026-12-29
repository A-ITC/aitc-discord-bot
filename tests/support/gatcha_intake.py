"""Shared fixtures for gatcha intake tests."""

import os
import unittest
from unittest.mock import Mock, patch
from adapters import aws_runtime as runtime
from domain.services.management_authorization import ADMIN_ROLE_ID
from adapters.outbound.dynamodb import GatchaRepositories
from composition import build_service as Service
from adapters.inbound.discord.history import history_job
from tests.support.fake_dynamodb import MemoryTable
from tests.support.interactions import interactions, event_for, APP_ID, GUILD_ID


CHANNEL = "333333333333333333"


NOW = 1000000


class CallbackIntakeFixture(unittest.TestCase):
    def setUp(self):
        self.table, self.queue = MemoryTable(), Mock()
        self.repositories = GatchaRepositories(table=self.table)
        self.events = []
        self.request = {
            "type": 2,
            "id": "777777777777777777",
            "application_id": APP_ID,
            "guild_id": GUILD_ID,
            "channel_id": CHANNEL,
            "token": "private-interaction-token",
            "member": {"roles": [ADMIN_ROLE_ID]},
            "data": {
                "type": 1,
                "name": "gatcha",
                "options": [
                    {
                        "type": 2,
                        "name": "channel",
                        "options": [{"type": 1, "name": "add"}],
                    }
                ],
            },
        }
        self.network = self.enter(
            patch("adapters.outbound.discord.transport.request", side_effect=self.http)
        )
        self.aws = self.enter(
            patch.object(runtime, "aws", side_effect=self.aws_clients)
        )
        self.enter(
            patch.object(
                runtime, "settings", return_value=(GUILD_ID, "https://example.com")
            )
        )
        self.enter(
            patch("adapters.inbound.discord.command_input.time.time", return_value=NOW)
        )
        self.enter(
            patch.dict(os.environ, GATCHA_QUEUE_URL="queue", ALLOWED_GUILD_IDS=GUILD_ID)
        )
        self.service, self.discord = self.worker()
        self.enter(patch("composition.execution_service", return_value=self.service))
        self.queue.send_message.side_effect = lambda **kwargs: self.events.append(
            "queue"
        )

    def enter(self, context):
        value = context.start()
        self.addCleanup(context.stop)
        return value

    def http(self, host, method, path, headers, body, **kwargs):
        self.assertNotIn("Authorization", headers)
        if method == "POST" and path.endswith("/callback"):
            self.events.append("callback")
            self.assertEqual(kwargs["timeout"], 2)
            return 204, b""
        if method == "PATCH" and path.endswith("/messages/@original"):
            self.events.append("error_reply")
            return 200, b'{"id":"888888888888888888"}'
        raise AssertionError("Unexpected HTTP request")

    def aws_clients(self):
        self.assertIn(
            "callback",
            self.events,
            "AWS must not initialize before the callback completes",
        )
        self.events.append("aws")
        return self.repositories, self.queue, None

    def invoke(self, request=None):
        response = interactions.lambda_handler(event_for(request or self.request), None)
        return response

    def record(self):
        return self.repositories.slash_commands_history.find_by_job(
            history_job(self.request)
        )

    def worker(self):
        discord = Mock()
        discord.channel.return_value = {"id": CHANNEL, "guild_id": GUILD_ID, "type": 0}
        service = Service(
            self.repositories,
            discord,
            Mock(),
            GUILD_ID,
            {GUILD_ID},
            "https://example.com",
            clock=lambda: NOW,
        )
        return service, discord
