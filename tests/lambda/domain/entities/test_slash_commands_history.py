"""Tests for lambda/domain/entities/slash_commands_history.py."""

from tests.support.dependency_rules import assert_inward_dependencies
import unittest


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "domain/entities/slash_commands_history.py",
            {"botocore", "boto3", "composition", "adapters", "application"},
        )
