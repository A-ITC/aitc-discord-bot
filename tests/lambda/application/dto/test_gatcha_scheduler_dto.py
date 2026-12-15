"""Tests for lambda/application/dto/gatcha_scheduler_dto.py."""
from datetime import datetime, timezone
import unittest
from application.dto.gatcha_scheduler_dto import GatchaSchedulerInput
from tests.support.dependency_rules import assert_inward_dependencies


class GatchaSchedulerDtoTests(unittest.TestCase):
    def test_rejects_naive_or_non_hourly_input(self):
        stamp = datetime(2026, 12, 7, tzinfo=timezone.utc)
        for value in (stamp.replace(tzinfo=None), stamp.replace(minute=1),
                      stamp.replace(second=1), stamp.replace(microsecond=1)):
            with self.subTest(stamp=value), self.assertRaises(ValueError):
                GatchaSchedulerInput(value)


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(self, 'application/dto/gatcha_scheduler_dto.py', {'adapters', 'botocore', 'boto3', 'composition'})
