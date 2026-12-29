"""Shared fixtures for gatcha errors tests."""

import unittest
import tests.support.gatcha as fixtures
from tests.support.gatcha import add_work


class DiscordFailureFixture(unittest.TestCase):
    def fixture(self):
        fixture = fixtures.DeliveryFixture()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        add_work(fixture.store)
        return fixture
