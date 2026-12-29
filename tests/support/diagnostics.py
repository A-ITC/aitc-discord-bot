"""Shared fixtures for diagnostics tests."""

import unittest
import tests.support.gatcha as fixtures
from tests.support.gatcha import add_work


JOB = "777777777777777777"


def sqs_record(body, message_id="sqs-record"):
    return {"messageId": message_id, "eventSource": "aws:sqs", "body": body}


class RecoveryLoggingFixture(unittest.TestCase):
    def fixture(self):
        fixture = fixtures.DeliveryFixture()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        add_work(fixture.store)
        return fixture
