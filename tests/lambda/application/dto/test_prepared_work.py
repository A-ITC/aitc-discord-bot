"""Tests for lambda/application/dto/prepared_work.py."""

from tests.support.dependency_rules import assert_inward_dependencies
import unittest


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "application/dto/prepared_work.py",
            {"adapters", "botocore", "boto3", "composition"},
        )
