"""Shared fixtures for repositories tests."""

import unittest
from adapters.outbound.dynamodb import GatchaRepositories
from tests.support.fake_dynamodb import MemoryTable


def job(action="draw", **values):
    return {
        "id": "job",
        "action": {"command": "gatcha", "sub_command": action.replace("_", " ")},
        "timestamp": 1000000,
        "guild_id": "destination",
        "channel_id": "destination-channel",
        "source_guild_id": "source",
        "args": {},
        "token": "never-store-this-token",
        **values,
    }


class RepositoryFixture(unittest.TestCase):
    def setUp(self):
        self.table = MemoryTable()
        self.repositories = GatchaRepositories(table=self.table)
