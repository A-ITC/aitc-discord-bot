"""Tests for lambda/adapters/outbound/dynamodb/dynamo_repository.py."""

import unittest
from unittest.mock import Mock
from botocore.exceptions import ClientError
from adapters.outbound.dynamodb import GatchaHistoryRepository
from tests.support.gatcha import NOW, job


class GatchaProtocolTests(unittest.TestCase):
    def test_only_conditional_conflicts_are_treated_as_duplicate_claims(self):
        table = Mock()
        table.update_item.side_effect = ClientError(
            {"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem"
        )
        self.assertIsNone(GatchaHistoryRepository(table=table).claim(job(), NOW))
        table.update_item.side_effect = ClientError(
            {"Error": {"Code": "AccessDeniedException"}}, "UpdateItem"
        )
        with self.assertRaises(ClientError):
            GatchaHistoryRepository(table=table).claim(job(), NOW)
