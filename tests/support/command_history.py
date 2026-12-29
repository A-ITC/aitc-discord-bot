"""Shared fixtures for command history tests."""

import unittest
from unittest.mock import Mock, patch
from adapters.inbound.discord.history import history_job
from adapters.config import Config
from adapters.inbound.discord.interactions import dispatch as _dispatch
from composition import interaction_dependencies, build_service as Service
from adapters import aws_runtime as runtime
from domain.services.management_authorization import ADMIN_ROLE_ID
from adapters.outbound.dynamodb import GatchaRepositories
from tests.support.fake_dynamodb import MemoryTable


def dispatch(request, config):
    from dataclasses import replace

    dependencies = interaction_dependencies()

    def capture(command, **_):
        dispatch.last_job = command.job

    service = Mock()
    service.execute.side_effect = capture
    dependencies = replace(
        dependencies, intake=replace(dependencies.intake, executor=lambda: service)
    )
    return _dispatch(request, config, dependencies)


APP, GUILD, CHANNEL = "111111111111111111", "222222222222222222", "333333333333333333"


NOW = 1000000


def interaction(name="ping", options=None):
    return {
        "id": "777777777777777777",
        "application_id": APP,
        "type": 2,
        "guild_id": GUILD,
        "channel_id": CHANNEL,
        "token": "private-token",
        "member": {"roles": [ADMIN_ROLE_ID]},
        "data": {"type": 1, "name": name, "options": options or []},
    }


class CommandHistoryFixture(unittest.TestCase):
    def setUp(self):
        self.table, self.queue = MemoryTable(), Mock()
        self.repositories = GatchaRepositories(table=self.table)
        self.config = Config(APP, b"0" * 32, frozenset({GUILD}))
        patches = [
            patch.object(
                runtime, "aws", return_value=(self.repositories, self.queue, None)
            ),
            patch.object(
                runtime, "settings", return_value=(GUILD, "https://example.com")
            ),
            patch("adapters.inbound.discord.command_input.time.time", return_value=NOW),
            patch.dict("os.environ", GATCHA_QUEUE_URL="queue"),
        ]
        for context in patches:
            context.start()
            self.addCleanup(context.stop)
        callback = patch(
            "adapters.outbound.discord.transport.Discord.acknowledge", return_value=True
        )
        error_reply = patch("adapters.outbound.discord.transport.Discord.reply")
        self.callback, self.error_reply = callback.start(), error_reply.start()
        self.addCleanup(callback.stop)
        self.addCleanup(error_reply.stop)
        self.discord = Mock()
        self.discord.channel.return_value = {
            "id": CHANNEL,
            "guild_id": GUILD,
            "type": 0,
        }
        self.discord.message.return_value = {
            "id": "444444444444444444",
            "channel_id": CHANNEL,
            "timestamp": "2026-01-01T00:00:00Z",
            "content": "work",
            "attachments": [],
            "author": {"id": "555555555555555555", "username": "author"},
        }
        self.discord.attachments.return_value = []
        self.discord.guild_member.return_value = None
        self.discord.reply.return_value = self.discord.post.return_value = {
            "id": "666666666666666666"
        }
        self.service = Service(
            self.repositories,
            self.discord,
            Mock(resolve=Mock(return_value=None)),
            GUILD,
            {GUILD},
            "https://example.com",
            clock=lambda: NOW,
        )

    def record(self, request):
        return self.repositories.slash_commands_history.find_by_job(
            history_job(request)
        )

    def queued_job(self):
        return dispatch.last_job

    def draw(self):
        request = interaction("gatcha", [{"type": 1, "name": "draw"}])
        self.table.put(f"SOURCES|{GUILD}", CHANNEL, channel_id=CHANNEL, active=True)
        self.table.put(
            f"WORKS|{GUILD}",
            f"{CHANNEL}|444444444444444444",
            channel_id=CHANNEL,
            message_id="444444444444444444",
            active=True,
        )
        self.assertIsNone(dispatch(request, self.config))
        return request, self.queued_job()
