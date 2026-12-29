"""Tests for lambda/application/dto/reply_target.py."""

from tests.support.dependency_rules import assert_inward_dependencies
import unittest


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "application/dto/reply_target.py",
            {"adapters", "botocore", "boto3", "composition"},
        )
