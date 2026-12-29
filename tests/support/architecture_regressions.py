"""Shared fixtures for architecture regressions tests."""

import unittest
import tests.support.gatcha as fixtures


class ArchitectureRegressionFixture(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.DeliveryFixture()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.service, self.repositories = fixture.service, fixture.repositories
        self.discord = fixture.discord
