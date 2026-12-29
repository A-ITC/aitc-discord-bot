"""Shared fixtures for command strategies tests."""

import json
import unittest
import tests.support.gatcha as fixtures
from adapters.inbound.discord.history import history_job
from adapters.inbound.discord.command_input import prepare
from adapters.config import Config
from adapters.inbound.discord.interactions import parse_interaction
from tests.support.gatcha import SOURCE, DEST, APP, NOW


class CommandStrategyFixture(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.DeliveryFixture()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.service, self.repositories, self.discord = (
            fixture.service,
            fixture.repositories,
            fixture.discord,
        )
        self.config = Config(APP, b"0" * 32, frozenset({SOURCE, DEST}))

    def message(self, request):
        return json.loads(
            json.dumps(
                prepare(
                    parse_interaction(json.dumps(request).encode()),
                    self.config,
                    now=NOW,
                )
            )
        )

    def history(self, request):
        return self.repositories.slash_commands_history.find_by_job(
            history_job(request)
        )
