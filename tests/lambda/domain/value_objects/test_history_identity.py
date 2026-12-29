"""Tests for lambda/domain/value_objects/history_identity.py."""

from tests.support.dependency_rules import assert_inward_dependencies
import unittest
from domain.value_objects.history_identity import HistoryIdentity
from domain.value_objects.command_action import CommandAction


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "domain/value_objects/history_identity.py",
            {"botocore", "boto3", "composition", "adapters", "application"},
        )


class HistoryIdentityTests(unittest.TestCase):
    def test_history_identity_is_immutable(self):
        identity = HistoryIdentity(
            "job", 0, "guild", "channel", CommandAction("ping", "")
        )
        with self.assertRaises(AttributeError):
            identity.job_id = "other"
