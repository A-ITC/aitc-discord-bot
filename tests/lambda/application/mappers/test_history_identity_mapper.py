"""Tests for lambda/application/mappers/history_identity_mapper.py."""

from tests.support.dependency_rules import assert_inward_dependencies
import unittest
from application.mappers.history_identity_mapper import history_identity
from tests.support.gatcha import job


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "application/mappers/history_identity_mapper.py",
            {"adapters", "botocore", "boto3", "composition"},
        )


class HistoryIdentityMapperTests(unittest.TestCase):
    def test_history_identity_has_no_reply_credentials(self):
        identity = history_identity(job())
        self.assertNotIn("test-token", repr(identity))
        self.assertFalse(hasattr(identity, "token"))
